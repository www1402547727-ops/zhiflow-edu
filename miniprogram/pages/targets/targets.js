const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    activeTab: 'class',
    month: '',
    classes: [],
    oneToOnes: [],
    locations: [],
    loading: true
  },

  onLoad(options) {
    if (options && options.tab) {
      this.setData({ activeTab: options.tab })
    }
  },

  onShow() {
    this.load()
  },

  switchTab(event) {
    const tab = event.currentTarget.dataset.tab
    if (!tab || tab === this.data.activeTab) return
    this.setData({ activeTab: tab })
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const data = await api.get('/api/targets')
      const classes = (data.classes || []).map((item) => {
        const names = (item.members || []).map((m) => m.name).filter(Boolean)
        const preview =
          names.length > 6
            ? names.slice(0, 6).join('、') + ' 等 ' + names.length + ' 人'
            : names.join('、')
        return {
          ...item,
          memberPreview: preview
        }
      })
      this.setData({
        month: data.month,
        classes,
        oneToOnes: data.one_to_one_students || [],
        locations: data.locations || [],
        loading: false
      })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  addTarget(event) {
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=' + event.currentTarget.dataset.type
    })
  },

  editClass(event) {
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=class&id=' + event.currentTarget.dataset.id
    })
  },

  editOne(event) {
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=one&id=' + event.currentTarget.dataset.id
    })
  },

  editLocation(event) {
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=location&id=' + event.currentTarget.dataset.id
    })
  },

  openMembers(event) {
    wx.navigateTo({
      url: '/pages/class-members/class-members?id=' + event.currentTarget.dataset.id
    })
  },

  openHours(event) {
    wx.navigateTo({
      url: '/pages/hours/hours?id=' + event.currentTarget.dataset.id
    })
  },

  openStudent(event) {
    wx.navigateTo({
      url: '/pages/student-detail/student-detail?id=' + event.currentTarget.dataset.id
    })
  },

  deleteTarget(event) {
    const type = event.currentTarget.dataset.type
    const id = event.currentTarget.dataset.id
    const name = event.currentTarget.dataset.name
    const endpoint =
      type === 'class'
        ? '/api/classes/' + id
        : type === 'one'
          ? '/api/one-to-one/' + id
          : '/api/locations/' + id
    wx.showModal({
      title: '确认删除',
      content:
        type === 'location'
          ? '有关联记录的地点不能删除，建议改为停用。'
          : '“' + name + '”有课程或课时记录时，系统会拒绝删除。',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.remove(endpoint)
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  }
})
