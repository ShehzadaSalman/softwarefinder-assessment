import { useEffect, useState } from 'react'
import type { CallSummary, CallTranscript, Utterance } from './types'

const API = import.meta.env.VITE_API_URL ?? 'http://localhost:3001'

function msToTimestamp(ms: number): string {
  const totalSecs = Math.floor(ms / 1000)
  const m = Math.floor(totalSecs / 60)
  const s = totalSecs % 60
  const ms3 = String(ms % 1000).padStart(3, '0')
  return m > 0 ? `${m}:${String(s).padStart(2, '0')}.${ms3}` : `${s}.${ms3}s`
}

function Bubble({ u }: { u: Utterance }) {
  const isUser = u.speaker === 'user'

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: isUser ? 'flex-end' : 'flex-start',
      marginBottom: 16,
    }}>
      {u.interrupted && (
        <span style={{
          alignSelf: isUser ? 'flex-end' : 'flex-start',
          fontSize: 11,
          fontWeight: 700,
          color: '#c2410c',
          background: '#fff7ed',
          border: '1px solid #fed7aa',
          borderRadius: 4,
          padding: '1px 7px',
          marginBottom: 4,
          letterSpacing: '0.03em',
        }}>
          ⚡ INTERRUPTED
        </span>
      )}
      <div style={{
        maxWidth: '68%',
        padding: '10px 14px',
        borderRadius: isUser ? '16px 16px 4px 16px' : '16px 16px 16px 4px',
        background: isUser ? '#2563eb' : (u.interrupted ? '#fff7ed' : '#f3f4f6'),
        color: isUser ? '#fff' : '#111827',
        border: u.interrupted ? '1.5px solid #fb923c' : '1.5px solid transparent',
        fontSize: 14,
        lineHeight: 1.55,
      }}>
        {u.text}
      </div>
      <span style={{ fontSize: 11, color: '#9ca3af', marginTop: 3 }}>
        {isUser ? 'User' : 'Agent'} · {msToTimestamp(u.start_ms)} – {msToTimestamp(u.end_ms)}
      </span>
    </div>
  )
}

function CallList({
  calls,
  selected,
  onSelect,
}: {
  calls: CallSummary[]
  selected: string | null
  onSelect: (id: string) => void
}) {
  return (
    <aside style={{
      width: 280,
      flexShrink: 0,
      borderRight: '1px solid #e5e7eb',
      background: '#fff',
      display: 'flex',
      flexDirection: 'column',
      overflow: 'hidden',
    }}>
      <div style={{ padding: '16px 20px', borderBottom: '1px solid #e5e7eb' }}>
        <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600, color: '#111827' }}>Calls</h2>
      </div>
      <div style={{ overflowY: 'auto', flex: 1 }}>
        {calls.length === 0 && (
          <p style={{ padding: '20px', color: '#9ca3af', fontSize: 13, margin: 0 }}>
            No calls recorded yet.
          </p>
        )}
        {calls.map(call => (
          <div
            key={call.call_id}
            onClick={() => onSelect(call.call_id)}
            style={{
              padding: '12px 20px',
              cursor: 'pointer',
              borderBottom: '1px solid #f3f4f6',
              borderLeft: selected === call.call_id ? '3px solid #2563eb' : '3px solid transparent',
              background: selected === call.call_id ? '#eff6ff' : 'transparent',
            }}
          >
            <p style={{ margin: 0, fontSize: 13, fontWeight: 500, color: '#111827', wordBreak: 'break-all' }}>
              {call.call_id}
            </p>
            <p style={{ margin: '3px 0 0', fontSize: 11, color: '#9ca3af' }}>
              {call.duration_ms != null
                ? `${(call.duration_ms / 1000).toFixed(1)}s`
                : 'in progress'}{' · '}
              {new Date(call.start_time).toLocaleString()}
            </p>
          </div>
        ))}
      </div>
    </aside>
  )
}

function TranscriptPanel({ transcript }: { transcript: CallTranscript }) {
  const interrupted = transcript.utterances.filter(u => u.interrupted)

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      {/* Header */}
      <div style={{
        padding: '12px 24px',
        borderBottom: '1px solid #e5e7eb',
        background: '#fff',
        display: 'flex',
        alignItems: 'center',
        gap: 12,
        flexShrink: 0,
      }}>
        <span style={{ fontSize: 13, fontWeight: 600, color: '#111827' }}>{transcript.call_id}</span>
        <span style={{ fontSize: 12, color: '#6b7280' }}>
          {transcript.utterances.length} utterances
          {transcript.duration_ms != null && ` · ${(transcript.duration_ms / 1000).toFixed(1)}s`}
        </span>
        {interrupted.length > 0 && (
          <span style={{
            marginLeft: 'auto',
            fontSize: 12,
            fontWeight: 600,
            color: '#c2410c',
            background: '#fff7ed',
            border: '1px solid #fed7aa',
            borderRadius: 4,
            padding: '2px 10px',
          }}>
            ⚡ {interrupted.length} interruption{interrupted.length > 1 ? 's' : ''}
          </span>
        )}
      </div>

      {/* Bubbles */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px' }}>
        {transcript.utterances.map((u, i) => <Bubble key={i} u={u} />)}
      </div>
    </div>
  )
}

export default function App() {
  const [calls, setCalls] = useState<CallSummary[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [transcript, setTranscript] = useState<CallTranscript | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    fetch(`${API}/calls`)
      .then(r => r.json())
      .then(setCalls)
      .catch(() => setError('Could not reach transcript API. Is it running on port 3001?'))
  }, [])

  useEffect(() => {
    if (!selectedId) return
    setLoading(true)
    setTranscript(null)
    fetch(`${API}/calls/${selectedId}`)
      .then(r => r.json())
      .then(data => { setTranscript(data); setLoading(false) })
      .catch(() => setLoading(false))
  }, [selectedId])

  return (
    <div style={{
      display: 'flex',
      height: '100vh',
      fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
      background: '#f9fafb',
      overflow: 'hidden',
    }}>
      <CallList calls={calls} selected={selectedId} onSelect={setSelectedId} />

      <main style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        {error && (
          <div style={{ margin: 'auto', color: '#dc2626', fontSize: 14, padding: 24, textAlign: 'center' }}>
            {error}
          </div>
        )}
        {!error && !selectedId && (
          <div style={{ margin: 'auto', color: '#9ca3af', fontSize: 14 }}>
            Select a call to view the transcript
          </div>
        )}
        {!error && selectedId && loading && (
          <div style={{ margin: 'auto', color: '#9ca3af', fontSize: 14 }}>Loading…</div>
        )}
        {!error && transcript && !loading && <TranscriptPanel transcript={transcript} />}
      </main>
    </div>
  )
}
