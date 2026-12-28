/* The CUDA profiler is loaded by llama-server only. Count successful launches
 * for this process, rather than inferring inference from whole-device usage.
 * The gateway serializes requests and brackets them with counter reads.
 */
#define _POSIX_C_SOURCE 200809L
#include <cuda.h>
#include <cupti_callbacks.h>
#include <cupti_driver_cbid.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

struct record {
    char run[32];
    _Atomic uint64_t launches;
};
_Static_assert(sizeof(struct record) == 40, "unexpected evidence layout");
static struct record *sample;
static CUpti_SubscriberHandle subscriber;

static void CUPTIAPI count_launch(void *unused, CUpti_CallbackDomain domain,
                                CUpti_CallbackId id, const void *raw) {
    const CUpti_CallbackData *event = raw;
    if (domain == CUPTI_CB_DOMAIN_DRIVER_API && event->callbackSite == CUPTI_API_EXIT &&
        event->functionReturnValue && *(const CUresult *)event->functionReturnValue == CUDA_SUCCESS) {
        atomic_fetch_add_explicit(&sample->launches, 1, memory_order_relaxed);
    }
}

/* NVIDIA's CUDA_INJECTION64_PATH entry point. If instrumentation is unavailable
 * never publish readiness. No CUDA function may be called from the callback. */
int InitializeInjection(void) {
    const char *run = getenv("LOCALAI_ENGINE");
    if (!run || strlen(run) != 32) return 0;
    const char *path = "/run/evidence/launches.tmp";
    int fd = open(path, O_RDWR | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd < 0 || ftruncate(fd, sizeof(*sample)) < 0) return 0;
    sample = mmap(NULL, sizeof(*sample), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (sample == MAP_FAILED) return 0;
    memcpy(sample->run, run, 32);
    atomic_init(&sample->launches, 0);
    if (cuptiSubscribe(&subscriber, count_launch, NULL) != CUPTI_SUCCESS) return 0;
    const CUpti_CallbackId calls[] = {
        CUPTI_DRIVER_TRACE_CBID_cuLaunchKernel, CUPTI_DRIVER_TRACE_CBID_cuLaunchKernel_ptsz,
        CUPTI_DRIVER_TRACE_CBID_cuLaunchKernelEx, CUPTI_DRIVER_TRACE_CBID_cuLaunchKernelEx_ptsz,
        CUPTI_DRIVER_TRACE_CBID_cuGraphLaunch, CUPTI_DRIVER_TRACE_CBID_cuGraphLaunch_ptsz
    };
    for (size_t i = 0; i < sizeof(calls) / sizeof(calls[0]); ++i) {
        if (cuptiEnableCallback(1, subscriber, CUPTI_CB_DOMAIN_DRIVER_API, calls[i]) != CUPTI_SUCCESS)
            return 0;
    }
    return rename(path, "/run/evidence/launches") == 0;
}
