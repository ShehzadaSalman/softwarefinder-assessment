import Fastify from 'fastify'
import cors from '@fastify/cors'
import Database from 'better-sqlite3'
import path from 'path'

const DB_PATH = process.env.DB_PATH ?? path.resolve(__dirname, '../../python-backend/data/transcripts.db')
const PORT = Number(process.env.PORT ?? 3001)

// Open (or create) the DB so the API starts cleanly before any calls exist.
const db = new Database(DB_PATH)
db.exec(`
  CREATE TABLE IF NOT EXISTS calls (
    call_id     TEXT PRIMARY KEY,
    start_time  TEXT,
    duration_ms INTEGER,
    created_at  TEXT
  );
  CREATE TABLE IF NOT EXISTS utterances (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id     TEXT REFERENCES calls(call_id),
    speaker     TEXT,
    text        TEXT,
    start_ms    INTEGER,
    end_ms      INTEGER,
    interrupted BOOLEAN
  );
`)

interface CallRow {
  call_id: string
  start_time: string
  duration_ms: number | null
}

interface UtteranceRow {
  speaker: string
  text: string
  start_ms: number
  end_ms: number
  interrupted: number
}

async function start(): Promise<void> {
  const app = Fastify({ logger: true })

  await app.register(cors, { origin: true })

  app.get('/calls', async () => {
    return db
      .prepare('SELECT call_id, start_time, duration_ms FROM calls ORDER BY created_at DESC')
      .all() as CallRow[]
  })

  app.get<{ Params: { id: string } }>('/calls/:id', async (request, reply) => {
    const { id } = request.params

    const call = db
      .prepare('SELECT call_id, start_time, duration_ms FROM calls WHERE call_id = ?')
      .get(id) as CallRow | undefined

    if (!call) return reply.code(404).send({ error: 'Call not found' })

    const utterances = db
      .prepare(
        'SELECT speaker, text, start_ms, end_ms, interrupted FROM utterances WHERE call_id = ? ORDER BY start_ms'
      )
      .all(id) as UtteranceRow[]

    return {
      ...call,
      utterances: utterances.map(u => ({ ...u, interrupted: Boolean(u.interrupted) })),
    }
  })

  await app.listen({ port: PORT, host: '0.0.0.0' })
}

start().catch(err => {
  console.error(err)
  process.exit(1)
})
