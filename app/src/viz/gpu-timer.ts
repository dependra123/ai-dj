interface TimerExtension {
  TIME_ELAPSED_EXT: number
  GPU_DISJOINT_EXT: number
}

/** GPU time per frame, read back a few frames late. Stays at null where the driver has no timer. */
export class GpuTimer {
  ms: number | null = null
  private readonly extension: TimerExtension | null
  private readonly pending: WebGLQuery[] = []
  private readonly free: WebGLQuery[] = []
  private active: WebGLQuery | null = null

  constructor(private readonly gl: WebGL2RenderingContext) {
    this.extension = gl.getExtension('EXT_disjoint_timer_query_webgl2') as TimerExtension | null
  }

  begin(): void {
    if (!this.extension || this.pending.length > 8) return
    this.active = this.free.pop() ?? this.gl.createQuery()
    if (this.active) this.gl.beginQuery(this.extension.TIME_ELAPSED_EXT, this.active)
  }

  end(): void {
    const { gl, extension, active, pending } = this
    if (!extension) return
    if (active) {
      gl.endQuery(extension.TIME_ELAPSED_EXT)
      pending.push(active)
      this.active = null
    }
    const oldest = pending[0]
    if (!oldest || !gl.getQueryParameter(oldest, gl.QUERY_RESULT_AVAILABLE)) return
    if (!gl.getParameter(extension.GPU_DISJOINT_EXT)) {
      const ms = (gl.getQueryParameter(oldest, gl.QUERY_RESULT) as number) / 1e6
      this.ms = this.ms === null ? ms : this.ms + (ms - this.ms) * 0.05
    }
    this.free.push(oldest)
    pending.shift()
  }

  dispose(): void {
    this.free.forEach((query) => this.gl.deleteQuery(query))
    this.free.length = 0
    this.pending.forEach((query) => this.gl.deleteQuery(query))
    this.pending.length = 0
  }
}
