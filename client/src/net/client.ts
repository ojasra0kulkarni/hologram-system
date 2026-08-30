/**
 * WebSocket client with automatic reconnect, RTT measurement, and
 * stale-packet rejection.
 *
 * Stale rejection matters more than it sounds. Under Wi-Fi contention
 * messages can be delivered late but still in order, and a burst of queued
 * control frames applied all at once makes the object lurch. Every message
 * carries a timestamp; anything older than the newest already applied is
 * dropped outright.
 *
 * The clock skew problem: the PC's timeline and the phone's are unrelated, so
 * comparing `msg.ts` against `Date.now()` is meaningless. Instead the client
 * tracks the highest timestamp it has *seen* and rejects anything below it.
 * That needs no synchronised clock and is exactly the "discard obsolete
 * state" rule from the brief.
 */

import {
  decodeHandDebug,
  decodeObjectControl,
  type HandDebug,
  type ObjectControl,
  type WireHello,
  type WireMessage,
} from './protocol'

export type ConnectionState = 'connecting' | 'open' | 'closed' | 'error'

export interface ClientHandlers {
  onControl?(control: ObjectControl): void
  onHandDebug?(debug: HandDebug): void
  onHello?(hello: WireHello): void
  onStats?(stats: Record<string, unknown>): void
  onObjectSwitch?(objectId: string): void
  onEnergy?(e: { amplitude: number; energy: number; speaking: boolean; bands: number[] }): void
  onState?(state: ConnectionState, detail?: string): void
}

export interface ClientOptions {
  url?: string
  /** Ask the server for the landmark debug stream (dev UI only). */
  debug?: boolean
  pingIntervalMs?: number
}

export class HologramClient {
  private url: string
  private ws: WebSocket | null = null
  private handlers: ClientHandlers
  private wantDebug: boolean
  private pingIntervalMs: number
  private pingTimer: number | null = null
  private reconnectTimer: number | null = null
  private reconnectAttempt = 0
  private closedByUser = false

  /** Highest control timestamp applied so far; guards against stale frames. */
  private newestControlTs = -Infinity
  private newestDebugTs = -Infinity

  // Telemetry
  rtt = 0
  packets = 0
  dropped = 0
  lastMessageAt = 0
  state: ConnectionState = 'closed'

  constructor(handlers: ClientHandlers, opts: ClientOptions = {}) {
    this.handlers = handlers
    this.wantDebug = opts.debug ?? false
    this.pingIntervalMs = opts.pingIntervalMs ?? 2000
    this.url = opts.url ?? defaultWsUrl()
  }

  connect(): void {
    this.closedByUser = false
    this.setState('connecting')
    try {
      this.ws = new WebSocket(this.url)
    } catch (err) {
      this.setState('error', String(err))
      this.scheduleReconnect()
      return
    }

    this.ws.onopen = () => {
      this.reconnectAttempt = 0
      this.setState('open')
      this.send({ t: 'subscribe', debug: this.wantDebug })
      this.startPing()
    }

    this.ws.onmessage = (ev: MessageEvent<string>) => {
      this.packets++
      this.lastMessageAt = performance.now()
      let msg: WireMessage
      try {
        msg = JSON.parse(ev.data) as WireMessage
      } catch {
        return
      }
      this.dispatch(msg)
    }

    this.ws.onerror = () => {
      // The error event carries no useful detail in browsers; onclose follows.
      this.setState('error', 'socket error')
    }

    this.ws.onclose = (ev) => {
      this.stopPing()
      this.setState('closed', ev.reason || `code ${ev.code}`)
      if (!this.closedByUser) this.scheduleReconnect()
    }
  }

  private dispatch(msg: WireMessage): void {
    switch (msg.t) {
      case 'oc': {
        // Reject anything not newer than what we have already applied.
        if (msg.ts <= this.newestControlTs) {
          this.dropped++
          return
        }
        this.newestControlTs = msg.ts
        this.handlers.onControl?.(decodeObjectControl(msg))
        break
      }
      case 'hd': {
        if (msg.ts <= this.newestDebugTs) {
          this.dropped++
          return
        }
        this.newestDebugTs = msg.ts
        this.handlers.onHandDebug?.(decodeHandDebug(msg))
        break
      }
      case 'hello':
        this.handlers.onHello?.(msg)
        break
      case 'pong': {
        const sent = msg.cts
        if (typeof sent === 'number') {
          // Exponential average: a single congested packet should not make
          // the readout jump.
          const sample = performance.now() - sent
          this.rtt = this.rtt === 0 ? sample : this.rtt * 0.8 + sample * 0.2
        }
        break
      }
      case 'stats':
        this.handlers.onStats?.(msg as unknown as Record<string, unknown>)
        break
      case 'object':
        this.handlers.onObjectSwitch?.(msg.object)
        break
      case 'jv':
        this.handlers.onEnergy?.({
          amplitude: msg.a, energy: msg.e, speaking: msg.sp, bands: msg.b,
        })
        break
    }
  }

  setDebug(enabled: boolean): void {
    this.wantDebug = enabled
    this.send({ t: 'subscribe', debug: enabled })
  }

  setObject(objectId: string): void {
    this.send({ t: 'set_object', object: objectId })
  }

  send(payload: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload))
    }
  }

  private startPing(): void {
    this.stopPing()
    this.pingTimer = window.setInterval(() => {
      this.send({ t: 'ping', cts: performance.now() })
    }, this.pingIntervalMs)
  }

  private stopPing(): void {
    if (this.pingTimer !== null) {
      clearInterval(this.pingTimer)
      this.pingTimer = null
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) return
    // Capped exponential backoff: fast enough that walking back into Wi-Fi
    // range reconnects almost immediately, slow enough not to hammer a PC
    // that is genuinely off.
    const delay = Math.min(8000, 400 * 2 ** this.reconnectAttempt)
    this.reconnectAttempt++
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null
      this.connect()
    }, delay)
  }

  private setState(state: ConnectionState, detail?: string): void {
    this.state = state
    this.handlers.onState?.(state, detail)
  }

  /** ms since the last message of any kind, or Infinity if never. */
  get sinceLastMessage(): number {
    return this.lastMessageAt === 0 ? Infinity : performance.now() - this.lastMessageAt
  }

  close(): void {
    this.closedByUser = true
    this.stopPing()
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    this.ws?.close()
    this.ws = null
  }
}

/**
 * Derive the socket URL from the page URL.
 *
 * Deliberately not hard-coded: the phone loads the page from the PC's LAN
 * address, so the socket must go back to that same host. Matching the page
 * scheme (ws for http, wss for https) also keeps it clear of mixed-content
 * blocking, which would silently kill the connection on iOS.
 */
export function defaultWsUrl(): string {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${location.host}/ws`
}
