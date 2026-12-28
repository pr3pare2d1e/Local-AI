"""Launch a restricted-token connector without granting access to private account files.

Stage only CPython and its standard library, with isolated search paths and no
third-party packages. No launcher keys, worker state or Docker pipes are granted.
"""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import zipfile


class SID(c.Structure):
    _fields_ = [("sid", w.LPVOID), ("attributes", w.DWORD)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE),
                ("pid", w.DWORD), ("tid", w.DWORD)]


class Startup(c.Structure):
    _fields_ = [("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                ("dimensions_flags", w.DWORD * 8), ("show", w.WORD), ("count", w.WORD),
                ("padding", w.LPVOID), ("input", w.HANDLE), ("output", w.HANDLE), ("error", w.HANDLE)]


def runtime_files():
    home = Path(sys.base_prefix)
    return [home / "python.exe", home / ("python%d%d.dll" % sys.version_info[:2]),
            *home.glob("vcruntime*.dll"), *home.glob("python3.dll"), *(home / "DLLs").glob("*.dll"),
            *(home / "DLLs").glob("*.pyd"), Path(__file__).with_name("connector.py")]


def validate(root):
    """Run as the owner before granting restricted access or staging Python."""
    if not root.is_absolute() or root != root.resolve(strict=True):
        raise ValueError("Use an unlinked pairing directory")
    python = "python%d%d" % sys.version_info[:2]
    runtime = {f.name for f in runtime_files()} | {python + ".zip", python + "._pth"}
    keys = {"ca.crt", "client.crt", "client.key"}
    allowed = {"connector": keys.__contains__, "connector-runtime": runtime.__contains__,
               "outbox": re.compile(r"release\.json|[0-9a-f]{32}\.tmp").fullmatch,
               "acks": re.compile(r"ready-\d+|release-[0-9a-f]{64}\.ack|tmp[a-z0-9_]{8}").fullmatch}
    for name, accepts in allowed.items():
        folder = root / name
        if folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Unexpected connector directory link")
        for path in folder.iterdir():
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not accepts(path.name)
                    or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("Unexpected connector file in " + name)
    if not all((root / "connector" / key).is_file() for key in keys):
        raise ValueError("Missing connector material")


def prepare(base):
    home = Path(sys.base_prefix)
    name = "python%d%d" % sys.version_info[:2]
    archive = base / (name + ".zip")
    # Never grant a connector access to the user's actual Python installation.
    for item in runtime_files():
        shutil.copyfile(item, base / item.name)
    lib = home / "Lib"
    with zipfile.ZipFile(archive, "w") as bundle:
        for folder, dirs, files in os.walk(lib):
            dirs[:] = [d for d in dirs if d not in ("site-packages", "__pycache__", "test", "tests",
                                                     "idlelib", "tkinter", "ensurepip", "turtledemo")]
            for file in files:
                if file.endswith(".py"):
                    src = Path(folder) / file
                    bundle.write(src, src.relative_to(lib))
    (base / (name + "._pth")).write_text(archive.name + "\n.\n", encoding="ascii")


def check(success):
    if not success:
        raise c.WinError(c.get_last_error())


def launch(root):
    base = root / "connector-runtime"
    prepare(base)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    api = c.WinDLL("advapi32", use_last_error=True)
    original, restricted = w.HANDLE(), w.HANDLE()
    check(api.OpenProcessToken(w.HANDLE(-1), 0x008B, c.byref(original)))
    # RESTRICTED, Everyone and Users permit the dedicated runtime, system
    # libraries and sockets while owner-only ACLs stay inaccessible.
    sids = (SID * 3)()
    for entry, name in zip(sids, ("S-1-5-12", "S-1-1-0", "S-1-5-32-545")):
        sid = w.LPVOID()
        check(api.ConvertStringSidToSidW(name, c.byref(sid)))
        entry.sid = sid
    check(api.CreateRestrictedToken(original, 1, 0, None, 0, None, len(sids), sids, c.byref(restricted)))
    check(api.IsTokenRestricted(restricted))
    # Let the child access the kernel objects that it creates during startup.
    # This affects its new objects only, never the host desktop or engine ACLs.
    owner = subprocess.check_output([str(Path(os.environ["SystemRoot"]) / "System32/whoami.exe"),
                                     "/user", "/fo", "csv", "/nh"])
    sid = re.search(rb"S-1-5-21-[0-9-]+", owner).group().decode("ascii")
    dacl, sd, flag = c.c_void_p(), c.c_void_p(), w.BOOL()
    check(api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "D:(A;;GA;;;SY)(A;;GA;;;RC)(A;;GA;;;" + sid + ")", 1, c.byref(sd), None))
    check(api.GetSecurityDescriptorDacl(sd, c.byref(flag), c.byref(dacl), c.byref(flag)))
    check(api.SetTokenInformation(restricted, 6, c.byref(dacl), c.sizeof(dacl)))
    info, start = ProcessInfo(), Startup()
    start.size = c.sizeof(start)
    binary = str(base / "python.exe")
    command = subprocess.list2cmdline([binary, "-IBS", str(base / "connector.py"), "--root", str(root)])
    system = os.environ["SystemRoot"]
    env = c.create_unicode_buffer(f"PATH={system}\\System32\0SystemRoot={system}\0WINDIR={system}\0\0")
    check(api.CreateProcessAsUserW(restricted, binary, c.create_unicode_buffer(command),
                                   None, None, False, 0x08000400, env,
                                   str(base), c.byref(start), c.byref(info)))
    child = w.HANDLE(info.process)
    ready = root / "acks" / ("ready-" + str(info.pid))
    for _ in range(100):
        if kernel.WaitForSingleObject(child, 100) == 0:
            code = w.DWORD()
            kernel.GetExitCodeProcess(child, c.byref(code))
            raise RuntimeError(f"Restricted connector exited during startup ({code.value})")
        if ready.is_file():
            ready.unlink()
            print(info.pid)
            return
    kernel.TerminateProcess(child, 1)
    raise RuntimeError("Restricted connector startup timed out")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    validate(directory)
    if sys.argv[2:] != ["--check"]:
        launch(directory)
