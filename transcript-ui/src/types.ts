export interface CallSummary {
  call_id: string
  start_time: string
  duration_ms: number | null
}

export interface Utterance {
  speaker: 'user' | 'agent'
  text: string
  start_ms: number
  end_ms: number
  interrupted: boolean
}

export interface CallTranscript extends CallSummary {
  utterances: Utterance[]
}
