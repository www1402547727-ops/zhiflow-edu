const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    student: {},
    items: [],
    initialHours: 0,
    typeOptions: [
      { value: 'renewal', label: '续费' },
      { value: 'adjustment', label: '课时调整' }
    ],
    typeIndex: 0,
    selectedTypeLabel: '续费',
    form: {
      hours_delta: '',
      occurred_at: format.localDate(),
      note: ''
    },
    saving: false,
    savingInitial: false
  },

  onLoad(options) {
    this.setData({ id: Number(options.id) })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const data = await api.get('/api/one-to-one/' + this.data.id + '/hours')
      this.setData({
        student: data.student || {},
        items: data.items || [],
        initialHours: Number((data.student && data.student.total_hours) || 0)
      })
      wx.setNavigationBarTitle({
        title: ((data.student && data.student.name) || '') + '课时记录'
      })
    } catch (error) {
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onInput(event) {
    this.setData({
      ['form.' + event.currentTarget.dataset.field]: event.detail.value
    })
  },

  onInitialInput(event) {
    this.setData({ initialHours: event.detail.value })
  },

  onTypeChange(event) {
    const typeIndex = Number(event.detail.value)
    this.setData({
      typeIndex,
      selectedTypeLabel: this.data.typeOptions[typeIndex].label
    })
  },

  chooseDate(event) {
    this.setData({ 'form.occurred_at': event.detail.value })
  },

  async saveInitial() {
    this.setData({ savingInitial: true })
    try {
      await api.post('/api/one-to-one/' + this.data.id + '/hours', {
        transaction_type: 'initial',
        hours: Number(this.data.initialHours || 0)
      })
      wx.showToast({ title: '初始课时已修改', icon: 'success' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ savingInitial: false })
    }
  },

  async saveChange() {
    const selected = this.data.typeOptions[this.data.typeIndex]
    const delta = Number(this.data.form.hours_delta)
    if (!delta) {
      wx.showToast({ title: '请填写课时数量', icon: 'none' })
      return
    }
    if (selected.value === 'adjustment' && !String(this.data.form.note || '').trim()) {
      wx.showToast({ title: '课时调整必须填写原因', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    try {
      await api.post('/api/one-to-one/' + this.data.id + '/hours', {
        transaction_type: selected.value,
        hours_delta: delta,
        occurred_at: this.data.form.occurred_at,
        note: this.data.form.note
      })
      wx.showToast({ title: '课时已更新', icon: 'success' })
      this.setData({
        form: {
          hours_delta: '',
          occurred_at: format.localDate(),
          note: ''
        }
      })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
