const DRAW_DURATION = 700
const GLOW_DURATION = 900
const GLOW_PULSE_DURATION = 450
const TOUCH_RESET_DELAY = 500
const TOUCH_MOVE_INTERVAL = 30

function clamp(value, minimum, maximum) {
  return Math.max(minimum, Math.min(maximum, value))
}

function easeOutCubic(progress) {
  return 1 - Math.pow(1 - progress, 3)
}

function formatNumber(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return number.toFixed(1).replace(/\.0$/, '')
}

function normalizeRows(items) {
  return (items || [])
    .filter((item) => {
      const score = Number(item.score)
      const fullScore = Number(item.full_score)
      return (
        item.score !== null &&
        item.score !== undefined &&
        Number.isFinite(score) &&
        Number.isFinite(fullScore) &&
        fullScore > 0
      )
    })
    .map((item) => {
      const score = Number(item.score)
      const fullScore = Number(item.full_score)
      return {
        ...item,
        score,
        full_score: fullScore,
        rate: clamp((score / fullScore) * 100, 0, 100)
      }
    })
    .sort((a, b) => {
      const dateOrder = String(a.exam_date || '').localeCompare(
        String(b.exam_date || '')
      )
      return dateOrder || Number(a.exam_id || 0) - Number(b.exam_id || 0)
    })
}

function computeAxisDomain(rows) {
  if (!rows || !rows.length) {
    return { minRate: 0, maxRate: 100, ticks: [0, 50, 100] }
  }
  const rates = rows.map((r) => r.rate)
  const lowest = Math.min(...rates)
  let minRate = 0
  if (lowest >= 76) {
    minRate = 60
  } else if (lowest >= 56) {
    minRate = 40
  } else if (lowest >= 36) {
    minRate = 20
  }
  const midRate = Math.round((minRate + 100) / 2)
  return {
    minRate,
    maxRate: 100,
    ticks: [minRate, midRate, 100]
  }
}

function traceSmoothPath(ctx, points, skipMoveTo) {
  if (!points.length) return
  if (!skipMoveTo) {
    ctx.moveTo(points[0].x, points[0].y)
  }
  if (points.length === 1) return
  if (points.length === 2) {
    const dx = (points[1].x - points[0].x) * 0.42
    ctx.bezierCurveTo(
      points[0].x + dx,
      points[0].y,
      points[1].x - dx,
      points[1].y,
      points[1].x,
      points[1].y
    )
    return
  }

  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[Math.max(0, i - 1)]
    const p1 = points[i]
    const p2 = points[i + 1]
    const p3 = points[Math.min(points.length - 1, i + 2)]
    const tension = 0.2
    let cp1x = p1.x + (p2.x - p0.x) * tension
    let cp1y = p1.y + (p2.y - p0.y) * tension
    let cp2x = p2.x - (p3.x - p1.x) * tension
    let cp2y = p2.y - (p3.y - p1.y) * tension
    const minY = Math.min(p1.y, p2.y)
    const maxY = Math.max(p1.y, p2.y)
    cp1y = clamp(cp1y, minY, maxY)
    cp2y = clamp(cp2y, minY, maxY)
    ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, p2.x, p2.y)
  }
}

function traceAreaPath(ctx, points, baseline) {
  if (!points.length) return
  ctx.moveTo(points[0].x, baseline)
  ctx.lineTo(points[0].x, points[0].y)
  traceSmoothPath(ctx, points, true)
  ctx.lineTo(points[points.length - 1].x, baseline)
  ctx.closePath()
}

Component({
  properties: {
    items: {
      type: Array,
      value: [],
      observer() {
        this.scheduleDraw()
      }
    }
  },

  data: {
    hasData: false
  },

  lifetimes: {
    ready() {
      this._ready = true
      this._hasEnteredViewport = false
      this._hasPlayed = false
      this._dataSignature = ''
      this.setupViewportObserver()
      this.scheduleDraw()
    },
    detached() {
      this._ready = false
      this.disconnectViewportObserver()
      this.cancelFrame()
      clearTimeout(this._viewportFallbackTimer)
      clearTimeout(this._touchResetTimer)
    }
  },

  methods: {
    setupViewportObserver() {
      if (typeof wx.createIntersectionObserver !== 'function') {
        this._viewportFallbackTimer = setTimeout(() => {
          this._hasEnteredViewport = true
          if (!this._hasPlayed) this.startAnimation()
        }, 80)
        return
      }

      this._viewportObserver = wx.createIntersectionObserver(this, {
        thresholds: [0.1]
      })
      this._viewportObserver
        .relativeToViewport()
        .observe('.score-chart', (result) => {
          const ratio = Number(result && result.intersectionRatio)
          if (!Number.isFinite(ratio) || ratio <= 0) return
          this._hasEnteredViewport = true
          this.disconnectViewportObserver()
          if (!this._hasPlayed) this.startAnimation()
        })
    },

    disconnectViewportObserver() {
      if (!this._viewportObserver) return
      this._viewportObserver.disconnect()
      this._viewportObserver = null
    },

    scheduleDraw() {
      if (!this._ready || this._drawScheduled) return
      this._drawScheduled = true
      wx.nextTick(() => {
        this._drawScheduled = false
        this.draw()
      })
    },

    draw() {
      if (!this._ready) return
      const rows = normalizeRows(this.properties.items)
      const dataSignature = rows
        .map((row) =>
          [
            row.exam_id || '',
            row.exam_date || '',
            row.score,
            row.full_score
          ].join(':')
        )
        .join('|')
      if (dataSignature !== this._dataSignature) {
        this._dataSignature = dataSignature
        this._hasPlayed = false
        if (this._animating) {
          this.cancelFrame()
          this._animating = false
        }
      }
      const hasData = rows.length > 0
      if (this.data.hasData !== hasData) {
        this.setData({ hasData })
      }

      this.createSelectorQuery()
        .select('#scoreTrend')
        .fields({ node: true, size: true, rect: true })
        .exec((result) => {
          const canvasInfo = result && result[0]
          if (
            !canvasInfo ||
            !canvasInfo.node ||
            !canvasInfo.width ||
            !canvasInfo.height
          ) {
            return
          }
          const canvas = canvasInfo.node
          const ctx = canvas.getContext('2d')
          const windowInfo = wx.getWindowInfo
            ? wx.getWindowInfo()
            : wx.getSystemInfoSync()
          const pixelRatio = Number(windowInfo.pixelRatio || 1)
          canvas.width = Math.round(canvasInfo.width * pixelRatio)
          canvas.height = Math.round(canvasInfo.height * pixelRatio)
          ctx.scale(pixelRatio, pixelRatio)

          this._canvas = canvas
          this._ctx = ctx
          this._canvasLeft = Number(canvasInfo.left || 0)
          this._canvasTop = Number(canvasInfo.top || 0)
          this._width = canvasInfo.width
          this._height = canvasInfo.height
          this._rows = rows
          this._touchIndex = -1
          if (this._hasEnteredViewport) {
            this.startAnimation()
          } else {
            ctx.clearRect(0, 0, canvasInfo.width, canvasInfo.height)
          }
        })
    },

    startAnimation() {
      if (
        !this._hasEnteredViewport ||
        !this._ctx ||
        !this._rows ||
        !this._rows.length
      ) {
        return
      }
      if (this._animating) return
      if (this._hasPlayed) {
        this.repaintStatic()
        return
      }
      this.cancelFrame()
      clearTimeout(this._touchResetTimer)
      this._hasPlayed = true
      this._animationStartedAt = Date.now()
      this._animating = true
      this.queueFrame()
    },

    queueFrame() {
      const canvas = this._canvas
      const tick = () => this.animateFrame()
      if (canvas && canvas.requestAnimationFrame) {
        this._frameType = 'canvas'
        this._frameId = canvas.requestAnimationFrame(tick)
      } else {
        this._frameType = 'timer'
        this._frameId = setTimeout(tick, 16)
      }
    },

    cancelFrame() {
      if (this._frameId === null || this._frameId === undefined) return
      if (
        this._frameType === 'canvas' &&
        this._canvas &&
        this._canvas.cancelAnimationFrame
      ) {
        this._canvas.cancelAnimationFrame(this._frameId)
      } else {
        clearTimeout(this._frameId)
      }
      this._frameId = null
      this._frameType = ''
    },

    animateFrame() {
      if (!this._animating || !this._ctx) return
      const elapsed = Date.now() - this._animationStartedAt
      const lineProgress = clamp(elapsed / DRAW_DURATION, 0, 1)
      const glowElapsed = Math.max(0, elapsed - DRAW_DURATION)
      this.paint(
        this._ctx,
        this._width,
        this._height,
        this._rows,
        lineProgress,
        glowElapsed
      )
      if (lineProgress < 1 || glowElapsed < GLOW_DURATION) {
        this.queueFrame()
      } else {
        this._animating = false
        this._frameId = null
        this.paint(
          this._ctx,
          this._width,
          this._height,
          this._rows,
          1,
          GLOW_DURATION
        )
      }
    },

    paint(ctx, width, height, rows, lineProgress, glowElapsed) {
      ctx.clearRect(0, 0, width, height)
      if (!rows.length) return

      const domain = computeAxisDomain(rows)
      const left = 42
      const right = 22
      const top = 38
      const bottom = 42
      const chartWidth = Math.max(1, width - left - right)
      const chartHeight = Math.max(1, height - top - bottom)
      const span = Math.max(1, domain.maxRate - domain.minRate)
      const pointX = (index) =>
        rows.length === 1
          ? left + chartWidth / 2
          : left + (index / (rows.length - 1)) * chartWidth
      const pointY = (rate) =>
        top +
        chartHeight -
        (clamp(rate - domain.minRate, 0, span) / span) * chartHeight
      const points = rows.map((item, index) => ({
        x: pointX(index),
        y: pointY(item.rate)
      }))
      const geometry = {
        left,
        right,
        top,
        bottom,
        chartWidth,
        chartHeight,
        domain,
        points
      }
      this._geometry = geometry

      this.drawGrid(ctx, geometry)

      const eased = easeOutCubic(lineProgress)
      const clipWidth = Math.max(0.01, chartWidth * eased)
      ctx.save()
      ctx.beginPath()
      ctx.rect(left - 16, 0, clipWidth + 36, height)
      ctx.clip()

      const gradient = ctx.createLinearGradient(0, top, 0, top + chartHeight)
      gradient.addColorStop(0, 'rgba(23, 122, 75, 0.11)')
      gradient.addColorStop(0.75, 'rgba(23, 122, 75, 0.02)')
      gradient.addColorStop(1, 'rgba(23, 122, 75, 0.0)')
      ctx.beginPath()
      traceAreaPath(ctx, points, top + chartHeight)
      ctx.fillStyle = gradient
      ctx.globalAlpha = 0.2 + eased * 0.8
      ctx.fill()
      ctx.globalAlpha = 1

      ctx.save()
      ctx.beginPath()
      traceSmoothPath(ctx, points)
      ctx.strokeStyle = '#177a4b'
      ctx.lineWidth = 3
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      ctx.stroke()
      ctx.restore()

      points.forEach((point, index) => {
        if (point.x > left + clipWidth + 1) return
        const isLatest = index === points.length - 1
        this.drawPoint(ctx, point, isLatest)
        if (
          this._touchIndex < 0 &&
          !isLatest &&
          rows.length <= 6 &&
          lineProgress > 0.85
        ) {
          this.drawMinorRateLabel(ctx, point, rows[index].rate, geometry)
        }
      })
      const latestIndex = points.length - 1
      if (
        this._touchIndex < 0 &&
        points[latestIndex].x <= left + clipWidth + 1
      ) {
        this.drawRateLabel(
          ctx,
          points[latestIndex],
          rows[latestIndex].rate,
          geometry
        )
      }
      ctx.restore()

      this.drawAxisLabels(ctx, rows, geometry, lineProgress)

      if (glowElapsed > 0 && this._touchIndex < 0) {
        this.drawLatestGlow(ctx, points[points.length - 1], glowElapsed)
      }
      if (this._touchIndex >= 0 && this._touchIndex < points.length) {
        this.drawTouchOverlay(
          ctx,
          rows[this._touchIndex],
          points[this._touchIndex],
          geometry,
          width
        )
      }
    },

    drawGrid(ctx, geometry) {
      const { left, top, chartWidth, chartHeight, domain } = geometry
      const span = Math.max(1, domain.maxRate - domain.minRate)
      domain.ticks.forEach((tick, idx) => {
        const y =
          top + chartHeight - ((tick - domain.minRate) / span) * chartHeight
        ctx.save()
        ctx.beginPath()
        if (idx > 0 && ctx.setLineDash) {
          ctx.setLineDash([4, 4])
        }
        ctx.moveTo(left, y)
        ctx.lineTo(left + chartWidth, y)
        ctx.strokeStyle = idx === 0 ? '#dce6e1' : '#e6efeb'
        ctx.lineWidth = 1
        ctx.stroke()
        ctx.restore()

        ctx.fillStyle = '#8b9a94'
        ctx.font = '600 10px sans-serif'
        ctx.textAlign = 'right'
        ctx.textBaseline = 'middle'
        ctx.fillText(tick + '%', left - 8, y)
      })
    },

    drawPoint(ctx, point, isLatest) {
      if (isLatest) {
        ctx.beginPath()
        ctx.arc(point.x, point.y, 9, 0, Math.PI * 2)
        ctx.fillStyle = 'rgba(23, 122, 75, 0.12)'
        ctx.fill()
      }
      ctx.beginPath()
      ctx.arc(point.x, point.y, isLatest ? 5.2 : 4.2, 0, Math.PI * 2)
      ctx.fillStyle = isLatest ? '#177a4b' : '#ffffff'
      ctx.fill()
      ctx.strokeStyle = isLatest ? '#ffffff' : '#177a4b'
      ctx.lineWidth = isLatest ? 2.2 : 2.5
      ctx.stroke()
    },

    drawMinorRateLabel(ctx, point, rate) {
      const text = Math.round(rate) + '%'
      const y = point.y - 12
      ctx.save()
      ctx.font = '600 10px sans-serif'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.95)'
      ctx.lineWidth = 3
      ctx.strokeText(text, point.x, y)
      ctx.fillStyle = '#68756c'
      ctx.fillText(text, point.x, y)
      ctx.restore()
    },

    drawRateLabel(ctx, point, rate, geometry) {
      const text = Math.round(rate) + '%'
      ctx.save()
      ctx.font = '700 10px sans-serif'
      const padX = 7
      const pillW = ctx.measureText(text).width + padX * 2
      const pillH = 18
      const pillX = clamp(
        point.x - pillW / 2,
        geometry.left,
        geometry.left + geometry.chartWidth - pillW
      )
      const pillY = Math.max(4, point.y - pillH - 10)
      this.drawRoundRect(ctx, pillX, pillY, pillW, pillH, 9)
      ctx.fillStyle = '#177a4b'
      ctx.fill()
      ctx.fillStyle = '#ffffff'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(text, pillX + pillW / 2, pillY + pillH / 2 + 0.5)
      ctx.restore()
    },

    drawAxisLabels(ctx, rows, geometry, lineProgress) {
      const maxLabels = 5
      let indexes = []
      if (rows.length <= maxLabels) {
        indexes = rows.map((_, index) => index)
      } else {
        const step = (rows.length - 1) / (maxLabels - 1)
        indexes = Array.from(
          new Set(
            Array.from({ length: maxLabels }, (_, i) => Math.round(i * step))
          )
        )
      }
      ctx.save()
      ctx.globalAlpha = lineProgress
      ctx.textBaseline = 'top'
      indexes.forEach((index) => {
        const date = String(rows[index].exam_date || '').trim()
        const label =
          date.length >= 10
            ? date.slice(5, 10).replace('-', '/')
            : date || '考试'
        const point = geometry.points[index]
        const isActive =
          this._touchIndex === index ||
          (this._touchIndex < 0 && index === rows.length - 1)
        ctx.fillStyle = isActive ? '#0f6b58' : '#8b9a94'
        ctx.font = isActive ? '700 10px sans-serif' : '500 10px sans-serif'
        const nearLeft = index === 0 && rows.length > 1
        const nearRight = index === rows.length - 1 && rows.length > 1
        const labelX = nearLeft
          ? Math.max(geometry.left, point.x - 6)
          : nearRight
            ? Math.min(geometry.left + geometry.chartWidth, point.x + 6)
            : point.x
        ctx.textAlign = nearLeft ? 'left' : nearRight ? 'right' : 'center'
        ctx.fillText(label, labelX, geometry.top + geometry.chartHeight + 12)
      })
      ctx.restore()
    },

    drawLatestGlow(ctx, point, glowElapsed) {
      if (glowElapsed < GLOW_DURATION) {
        const phase =
          (glowElapsed % GLOW_PULSE_DURATION) / GLOW_PULSE_DURATION
        const alpha = (1 - phase) * 0.2
        ;[16, 9].forEach((range, index) => {
          ctx.beginPath()
          ctx.arc(point.x, point.y, 6 + range * phase, 0, Math.PI * 2)
          ctx.strokeStyle = `rgba(15, 107, 88, ${alpha - index * 0.04})`
          ctx.lineWidth = 2
          ctx.stroke()
        })
        return
      }
      ctx.beginPath()
      ctx.arc(point.x, point.y, 12, 0, Math.PI * 2)
      ctx.fillStyle = 'rgba(22, 148, 122, 0.12)'
      ctx.fill()
    },

    drawTouchOverlay(ctx, row, point, geometry, width) {
      ctx.save()
      if (ctx.setLineDash) ctx.setLineDash([3, 3])
      ctx.beginPath()
      ctx.moveTo(point.x, geometry.top - 4)
      ctx.lineTo(point.x, geometry.top + geometry.chartHeight)
      ctx.strokeStyle = 'rgba(15, 107, 88, 0.45)'
      ctx.lineWidth = 1.2
      ctx.stroke()
      if (ctx.setLineDash) ctx.setLineDash([])

      ctx.beginPath()
      ctx.arc(point.x, point.y, 11, 0, Math.PI * 2)
      ctx.fillStyle = 'rgba(15, 107, 88, 0.16)'
      ctx.fill()

      ctx.beginPath()
      ctx.arc(point.x, point.y, 6, 0, Math.PI * 2)
      ctx.fillStyle = '#ffffff'
      ctx.fill()
      ctx.strokeStyle = '#0f6b58'
      ctx.lineWidth = 3.5
      ctx.stroke()

      const examTitle = String(row.name || row.subject || '考试').slice(0, 12)
      const dateStr = String(row.exam_date || '').slice(5, 10)
      const topLine = [examTitle, dateStr].filter(Boolean).join(' · ')
      const bottomLine =
        formatNumber(row.score) +
        '/' +
        formatNumber(row.full_score) +
        '分 · 得分率 ' +
        formatNumber(row.rate) +
        '%'

      ctx.font = '600 10px sans-serif'
      const topW = ctx.measureText(topLine).width
      ctx.font = '700 11px sans-serif'
      const bottomW = ctx.measureText(bottomLine).width
      const paddingX = 12
      const bubbleHeight = 42
      const bubbleWidth = Math.max(topW, bottomW) + paddingX * 2
      const bubbleX = clamp(
        point.x - bubbleWidth / 2,
        geometry.left - 24,
        width - 10 - bubbleWidth
      )
      const placeBelow = point.y < geometry.top + 48
      const bubbleY = placeBelow
        ? Math.min(
            geometry.top + geometry.chartHeight - bubbleHeight - 4,
            point.y + 16
          )
        : Math.max(2, point.y - bubbleHeight - 14)

      ctx.save()
      ctx.shadowColor = 'rgba(12, 36, 30, 0.18)'
      ctx.shadowBlur = 12
      ctx.shadowOffsetY = 4
      this.drawRoundRect(ctx, bubbleX, bubbleY, bubbleWidth, bubbleHeight, 10)
      ctx.fillStyle = '#0c241e'
      ctx.fill()
      ctx.restore()

      ctx.textAlign = 'left'
      ctx.textBaseline = 'middle'
      ctx.font = '500 10px sans-serif'
      ctx.fillStyle = 'rgba(255, 255, 255, 0.72)'
      ctx.fillText(topLine, bubbleX + paddingX, bubbleY + 14)

      ctx.font = '700 11px sans-serif'
      ctx.fillStyle = '#72e8c8'
      ctx.fillText(bottomLine, bubbleX + paddingX, bubbleY + 30)
      ctx.restore()
    },

    drawRoundRect(ctx, x, y, width, height, radius) {
      const safeRadius = Math.min(radius, width / 2, height / 2)
      ctx.beginPath()
      ctx.moveTo(x + safeRadius, y)
      ctx.lineTo(x + width - safeRadius, y)
      ctx.quadraticCurveTo(x + width, y, x + width, y + safeRadius)
      ctx.lineTo(x + width, y + height - safeRadius)
      ctx.quadraticCurveTo(
        x + width,
        y + height,
        x + width - safeRadius,
        y + height
      )
      ctx.lineTo(x + safeRadius, y + height)
      ctx.quadraticCurveTo(x, y + height, x, y + height - safeRadius)
      ctx.lineTo(x, y + safeRadius)
      ctx.quadraticCurveTo(x, y, x + safeRadius, y)
      ctx.closePath()
    },

    touchPosition(event) {
      const touch =
        (event.touches && event.touches[0]) ||
        (event.changedTouches && event.changedTouches[0])
      if (!touch) return null
      const x = Number.isFinite(Number(touch.x))
        ? Number(touch.x)
        : Number(touch.clientX || 0) - this._canvasLeft
      const y = Number.isFinite(Number(touch.y))
        ? Number(touch.y)
        : Number(touch.clientY || 0) - this._canvasTop
      return { x, y }
    },

    updateTouch(event) {
      const geometry = this._geometry
      if (!geometry || !geometry.points.length) return
      const position = this.touchPosition(event)
      if (!position) return
      let nearestIndex = 0
      let nearestDistance = Infinity
      geometry.points.forEach((point, index) => {
        const distance = Math.abs(point.x - position.x)
        if (distance < nearestDistance) {
          nearestDistance = distance
          nearestIndex = index
        }
      })
      if (nearestIndex === this._touchIndex) return
      this._touchIndex = nearestIndex
      if (wx.vibrateShort) {
        wx.vibrateShort({ type: 'light' })
      }
      if (!this._animating) this.repaintStatic()
    },

    repaintStatic() {
      if (!this._ctx || !this._rows || !this._width || !this._height) return
      this.paint(
        this._ctx,
        this._width,
        this._height,
        this._rows,
        1,
        GLOW_DURATION
      )
    },

    onTouchStart(event) {
      clearTimeout(this._touchResetTimer)
      this._lastTouchMoveAt = 0
      this.updateTouch(event)
    },

    onTouchMove(event) {
      const now = Date.now()
      if (now - this._lastTouchMoveAt < TOUCH_MOVE_INTERVAL) return
      this._lastTouchMoveAt = now
      this.updateTouch(event)
    },

    onTouchEnd() {
      clearTimeout(this._touchResetTimer)
      this._touchResetTimer = setTimeout(() => {
        this._touchIndex = -1
        if (!this._animating) this.repaintStatic()
      }, TOUCH_RESET_DELAY)
    }
  }
})
