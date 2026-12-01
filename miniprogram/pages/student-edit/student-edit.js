const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    loading: true,
    saving: false,
    form: {
      name: '',
      school: '',
      grade: '',
      contact: '',
      status: '在读',
      note: ''
    }
  },

  onLoad(options) {
    this.setData({ id: Number(options.id) })
    this.load()
  },

  async load() {
    try {
      const data = await api.get('/api/students/' + this.data.id)
      this.setData({ form: { ...data.student }, loading: false })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onInput(event) {
    this.setData({
      ['form.' + event.currentTarget.dataset.field]: event.detail.value
    })
  },

  chooseStatus(event) {
    this.setData({ 'form.status': event.currentTarget.dataset.value })
  },

  async save() {
    if (!String(this.data.form.name || '').trim()) {
      wx.showToast({ title: '请填写姓名', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    try {
      await api.put('/api/students/' + this.data.id, this.data.form)
      wx.showToast({ title: '已保存', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 450)
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
