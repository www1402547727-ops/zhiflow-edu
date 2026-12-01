const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

const VIRTUAL_WIDTH = 690
const MAX_DRAW_RETRIES = 4

Page({
  behaviors: [pageShare],
  data: {
    studentId: 0,
    report: null,
    loading: true,
    exporting: false,
    canvasWidth: VIRTUAL_WIDTH,
    canvasHeight: 1160,
    canvasError: false
  },

  onLoad(options) {
    const app = getApp()
    const user = (app && app.globalData.user) || {}
    const studentId = Number(options.studentId || user.student_id || 0)
    if (!app.globalData.token || !studentId) {
      wx.showToast({ title: '无法确定学生档案', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.setData({ studentId })
    this.load()
  },

  async load() {
    try {
      const report = await api.get(
        '/api/students/' + this.data.studentId + '/semester-report'
      )
      const feedbackCount = Math.min((report.feedback || []).length, 3)
      this.setData({
        report,
        loading: false,
        canvasError: false,
        canvasHeight: feedbackCount
          ? 980 + feedbackCount * 160 + 90
          : 1160
      }, () => {
        this.scheduleCanvasDraw()
      })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '报告加载失败', icon: 'none' })
    }
  },

  onUnload() {
    this._unloaded = true
    clearTimeout(this._drawRetryTimer)
  },

  scheduleCanvasDraw(attempt = 0) {
    if (this._unloaded) return
    wx.nextTick(() => {
      this.createSelectorQuery()
        .select('#reportCanvas')
        .fields({ node: true, size: true })
        .exec((result) => {
          const canvasInfo = result && result[0]
          if (
            !canvasInfo ||
            !canvasInfo.node ||
            !canvasInfo.width ||
            !canvasInfo.height
          ) {
            if (attempt < MAX_DRAW_RETRIES) {
              this._drawRetryTimer = setTimeout(() => {
                this.scheduleCanvasDraw(attempt + 1)
              }, 80)
              return
            }
            this.setData({ canvasError: true })
            wx.showToast({
              title: '报告画布加载失败，请返回后重试',
              icon: 'none'
            })
            return
          }
          this.draw(canvasInfo)
        })
    })
  },

  draw(canvasInfo) {
    const report = this.data.report
    if (!report) return
    const canvas = canvasInfo.node
    const width = VIRTUAL_WIDTH
    const height = this.data.canvasHeight
    const windowInfo = wx.getWindowInfo
      ? wx.getWindowInfo()
      : wx.getSystemInfoSync()
    const pixelRatio = Number(windowInfo.pixelRatio || 1)
    canvas.width = Math.round(canvasInfo.width * pixelRatio)
    canvas.height = Math.round(canvasInfo.height * pixelRatio)
    const ctx = canvas.getContext('2d')
    ctx.scale(canvas.width / width, canvas.height / height)
    this._canvas = canvas

    ctx.fillStyle = '#F6F7F4'
    ctx.fillRect(0, 0, width, height)
    ctx.fillStyle = '#0F6B58'
    ctx.fillRect(0, 0, width, 18)
    ctx.fillStyle = '#0C241E'
    ctx.font = '800 40px sans-serif'
    ctx.textAlign = 'left'
    ctx.fillText('ZhiFlow 知序', 42, 78)
    ctx.fillStyle = '#566862'
    ctx.font = '400 22px sans-serif'
    ctx.fillText('学期学习报告', 42, 116)

    const student = report.student || {}
    ctx.fillStyle = '#FFFFFF'
    this.roundRect(ctx, 32, 146, width - 64, 164, 22)
    ctx.fill()
    ctx.fillStyle = '#0C241E'
    ctx.font = '800 34px sans-serif'
    ctx.fillText(student.name || '学生', 58, 198)
    ctx.fillStyle = '#566862'
    ctx.font = '400 21px sans-serif'
    ctx.fillText(
      [student.school, student.grade].filter(Boolean).join(' · ') || '未填写学校年级',
      58,
      234
    )
    ctx.fillText((report.period && report.period.label) || '', 58, 270)

    const summary = report.summary || {}
    const tiles = [
      ['考试', String(summary.scored_count || 0)],
      ['课时', String(summary.lesson_count || 0)],
      ['总小时', String(summary.hours || 0)],
      ['平均得分率', summary.average_rate === null || summary.average_rate === undefined ? '—' : summary.average_rate + '%']
    ]
    tiles.forEach((tile, index) => {
      const x = 32 + (index % 2) * 322
      const y = 338 + Math.floor(index / 2) * 126
      ctx.fillStyle = '#FFFFFF'
      this.roundRect(ctx, x, y, 306, 108, 18)
      ctx.fill()
      ctx.fillStyle = '#0F6B58'
      ctx.font = '800 32px sans-serif'
      ctx.fillText(tile[1], x + 22, y + 48)
      ctx.fillStyle = '#566862'
      ctx.font = '400 19px sans-serif'
      ctx.fillText(tile[0], x + 22, y + 82)
    })

    const chartY = 620
    ctx.fillStyle = '#FFFFFF'
    this.roundRect(ctx, 32, chartY - 46, width - 64, 236, 22)
    ctx.fill()
    ctx.fillStyle = '#0C241E'
    ctx.font = '700 24px sans-serif'
    ctx.fillText('成绩趋势', 58, chartY - 12)
    const points = (report.grades || [])
      .filter((item) => item.score !== null && item.score !== undefined && Number(item.full_score) > 0)
      .slice()
      .reverse()
      .map((item) => Number(item.score) / Number(item.full_score))
    if (points.length) {
      const left = 68
      const right = width - 68
      const top = chartY + 24
      const bottom = chartY + 152
      ctx.strokeStyle = '#DCE8E3'
      ctx.lineWidth = 1
      for (let i = 0; i < 4; i += 1) {
        const y = top + ((bottom - top) * i) / 3
        ctx.beginPath()
        ctx.moveTo(left, y)
        ctx.lineTo(right, y)
        ctx.stroke()
      }
      ctx.strokeStyle = '#16947A'
      ctx.lineWidth = 4
      ctx.beginPath()
      points.forEach((rate, index) => {
        const x = points.length === 1 ? (left + right) / 2 : left + ((right - left) * index) / (points.length - 1)
        const y = bottom - Math.max(0, Math.min(1, rate)) * (bottom - top)
        if (index === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      })
      ctx.stroke()
      points.forEach((rate, index) => {
        const x = points.length === 1 ? (left + right) / 2 : left + ((right - left) * index) / (points.length - 1)
        const y = bottom - Math.max(0, Math.min(1, rate)) * (bottom - top)
        ctx.fillStyle = '#FFFFFF'
        ctx.beginPath()
        ctx.arc(x, y, 7, 0, Math.PI * 2)
        ctx.fill()
        ctx.strokeStyle = '#0F6B58'
        ctx.lineWidth = 3
        ctx.stroke()
      })
    } else {
      ctx.fillStyle = '#8B9A94'
      ctx.font = '400 21px sans-serif'
      ctx.fillText('暂时没有可绘制的成绩记录', 58, chartY + 80)
    }

    const weak = (report.weak_knowledge || []).slice(0, 4).map((item) => item.name)
    ctx.fillStyle = '#0C241E'
    ctx.font = '700 24px sans-serif'
    ctx.fillText('薄弱知识点', 58, 858)
    ctx.fillStyle = '#566862'
    ctx.font = '400 21px sans-serif'
    ctx.fillText(weak.length ? weak.join(' · ') : '暂时没有足够的知识点记录', 58, 895)

    const feedback = (report.feedback || []).slice(0, 3)
    const feedbackTop = 944
    ctx.fillStyle = '#0C241E'
    ctx.font = '700 24px sans-serif'
    ctx.fillText('老师课堂点评', 42, feedbackTop)
    if (feedback.length) {
      feedback.forEach((item, index) => {
        const top = feedbackTop + 24 + index * 160
        ctx.fillStyle = '#FFFFFF'
        this.roundRect(ctx, 32, top, width - 64, 138, 18)
        ctx.fill()
        ctx.fillStyle = '#0F6B58'
        ctx.font = '700 19px sans-serif'
        const label = [
          item.subject || '课堂反馈',
          item.plan_date || ''
        ].filter(Boolean).join(' · ')
        ctx.fillText(label, 54, top + 30)
        ctx.fillStyle = '#415047'
        ctx.font = '400 20px sans-serif'
        this.wrapCanvasText(
          ctx,
          item.content || '',
          54,
          top + 62,
          width - 108,
          22,
          3
        )
      })
    } else {
      ctx.fillStyle = '#939F97'
      ctx.font = '400 21px sans-serif'
      ctx.fillText('暂无已发布的课堂反馈', 42, feedbackTop + 42)
    }

    const footerY = this.data.canvasHeight - 34
    ctx.fillStyle = '#93A198'
    ctx.font = '400 18px sans-serif'
    ctx.fillText('数据由任课老师维护，仅供本人或家长查看', 42, footerY)
  },

  wrapCanvasText(ctx, text, x, y, maxWidth, lineHeight, maxLines) {
    const chars = String(text || '').split('')
    let line = ''
    let lineIndex = 0
    for (let index = 0; index < chars.length; index += 1) {
      const next = line + chars[index]
      if (ctx.measureText(next).width > maxWidth && line) {
        if (lineIndex === maxLines - 1) {
          ctx.fillText(line.slice(0, -1) + '…', x, y + lineIndex * lineHeight)
          return
        }
        ctx.fillText(line, x, y + lineIndex * lineHeight)
        lineIndex += 1
        line = chars[index]
      } else {
        line = next
      }
    }
    if (line && lineIndex < maxLines) {
      ctx.fillText(line, x, y + lineIndex * lineHeight)
    }
  },

  roundRect(ctx, x, y, width, height, radius) {
    ctx.beginPath()
    ctx.moveTo(x + radius, y)
    ctx.arcTo(x + width, y, x + width, y + height, radius)
    ctx.arcTo(x + width, y + height, x, y + height, radius)
    ctx.arcTo(x, y + height, x, y, radius)
    ctx.arcTo(x, y, x + width, y, radius)
    ctx.closePath()
  },

  exportImage() {
    if (this.data.exporting || !this.data.report) return
    if (!this._canvas) {
      wx.showToast({ title: '报告还在生成，请稍后再试', icon: 'none' })
      return
    }
    this.setData({ exporting: true })
    wx.canvasToTempFilePath(
      {
        canvas: this._canvas,
        x: 0,
        y: 0,
        width: this._canvas.width,
        height: this._canvas.height,
        destWidth: this._canvas.width,
        destHeight: this._canvas.height,
        fileType: 'png',
        success: (result) => {
          wx.saveImageToPhotosAlbum({
            filePath: result.tempFilePath,
            success() {
              wx.showToast({ title: '已保存到相册', icon: 'success' })
            },
            fail() {
              wx.previewImage({ urls: [result.tempFilePath] })
            },
            complete: () => this.setData({ exporting: false })
          })
        },
        fail: (error) => {
          this.setData({ exporting: false })
          wx.showToast({ title: error.errMsg || '导出失败', icon: 'none' })
        }
      },
      this
    )
  }
})
