const api = require('../../utils/api')

Page({
  data: {
    loading: true,
    error: '',
    items: []
  },

  onLoad() {
    const app = getApp()
    const user = app.globalData.user || {}
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    if (user.role !== 'teacher' || user.demo_mode) {
      wx.showToast({ title: '当前账号不能复核文件', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    this.setData({ loading: true, error: '' })
    try {
      const data = await api.get('/api/media-checks?status=manual_review')
      const items = (data.items || []).map((item) => ({
        ...item,
        reason: '',
        sourceLabel: item.upload_source_label || '老师上传',
        kindLabel: item.kind === 'sheet' ? '答题卡' : '考试试卷',
        canView: Boolean(item.url)
      }))
      this.setData({ loading: false, items })
    } catch (error) {
      this.setData({
        loading: false,
        error: error.message || '加载失败'
      })
    }
  },

  inputReason(event) {
    const id = Number(event.currentTarget.dataset.id)
    const items = this.data.items.map((item) =>
      Number(item.id) === id
        ? { ...item, reason: event.detail.value }
        : item
    )
    this.setData({ items })
  },

  openFile(event) {
    const id = Number(event.currentTarget.dataset.id)
    const item = this.data.items.find((row) => Number(row.id) === id)
    if (!item || !item.exam_id) return
    wx.showLoading({ title: '加载文件中' })
    api
      .downloadMedia({
        name: item.filename,
        kind: item.kind,
        exam_id: item.exam_id,
        student_id: item.student_id || null
      })
      .then((path) => {
        wx.hideLoading()
        if (/\.pdf$/i.test(item.filename || '')) {
          wx.openDocument({
            filePath: path,
            showMenu: true,
            fail() {
              wx.showToast({ title: 'PDF 打开失败', icon: 'none' })
            }
          })
          return
        }
        wx.previewImage({ current: path, urls: [path] })
      })
      .catch((error) => {
        wx.hideLoading()
        wx.showToast({
          title: error.message || '文件加载失败',
          icon: 'none'
        })
      })
  },

  review(event) {
    const id = Number(event.currentTarget.dataset.id)
    const decision = event.currentTarget.dataset.decision
    const item = this.data.items.find((row) => Number(row.id) === id)
    if (!item) return
    const reason = String(item.reason || '').trim()
    if (!reason) {
      wx.showToast({ title: '请先填写复核原因', icon: 'none' })
      return
    }
    const actionText = decision === 'passed' ? '通过' : '拒绝'
    wx.showModal({
      title: '确认' + actionText,
      content: '复核原因会写入审计记录。',
      confirmText: actionText,
      confirmColor: decision === 'passed' ? '#177A4B' : '#B33B3B',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.post('/api/media-checks/' + id + '/review', {
            decision,
            reason
          })
          wx.showToast({ title: '已' + actionText, icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({
            title: error.message || '复核失败',
            icon: 'none'
          })
        }
      }
    })
  }
})
