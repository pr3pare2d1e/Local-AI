import { readFileSync } from 'node:fs'
import { createServer } from './server.js'
import { socketRunner } from './runner.js'

const app = createServer({
  passwordHash: readFileSync('/run/operator.hash', 'utf8'),
  origin: process.env.PLATFORM_ORIGIN || '',
  run: socketRunner,
})
for (const signal of ['SIGTERM', 'SIGINT']) {
  process.once(signal, async () => {
    await app.close()
  })
}
await app.listen({ host: '0.0.0.0', port: 3000 })
