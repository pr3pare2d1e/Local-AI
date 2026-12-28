// Generate only synthetic fixtures. Real user files never enter the repository.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

function create(parent) {
  assert.ok(path.isAbsolute(parent))
  const dir = fs.mkdtempSync(path.join(parent, 'localai-test-'))
  const write = (file, data) => {
    const dest = path.join(dir, file)
    fs.mkdirSync(path.dirname(dest), { recursive: true })
    fs.writeFileSync(dest, data, { flag: 'wx' })
  }
  write('files/notes.txt', 'The synthetic text reference is TANGERINE-814.')
  write('files/config.ts', "export const syntheticFlag = 'OCEAN-620'\n")
  write('folder/east/reference.txt', 'The east depot ships test parts in case JADE-921.')
  write('folder/west/reference.txt', 'The west depot ships test parts in case SKY-382.')
  write('folder/west/old.txt', 'Retired reference AMBER-053.')
  write('other/reference.txt', 'The independent test project uses OAK-740.')
  const stream = 'BT /F1 14 Tf 64 700 Td (The sample PDF approval code is IRIS-679.) Tj ET'
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + stream.length + ' >>\nstream\n' + stream + '\nendstream'
  ]
  let pdf = '%PDF-1.4\n'
  const offsets = []
  for (const [i, value] of objects.entries()) {
    offsets.push(String(pdf.length).padStart(10, '0'))
    pdf += (i + 1) + ' 0 obj\n' + value + '\nendobj\n'
  }
  const start = pdf.length
  pdf += 'xref\n0 6\n0000000000 65535 f \n' + offsets.map(x => x + ' 00000 n \n').join('')
  pdf += 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n'
  write('files/sample.pdf', pdf)
  return dir
}
module.exports = { create }
