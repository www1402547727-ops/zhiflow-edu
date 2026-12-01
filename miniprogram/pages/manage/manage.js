const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    dashboard: {
      overdue_count: 0,
      low_hours: [],
      month: {
        label: '',
        total_lessons: 0,
        class_lessons: 0,
        one_lessons: 0
      }
    },
    counts: {
      classes: 0,
      oneToOnes: 0,
      locations: 0,
      students: 0
    },
    loading: true
  },

  onShow() {
    const app = getApp()
    const user = app.globalData.user || {}
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    if (user.role !== 'teacher') {
      wx.showToast({ title: '老师账号才能进入教务管理', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    this.setData({ loading: true })
    try {
      const [dashboard, targets, students] = await Promise.all([
        api.get('/api/dashboard'),
        api.get('/api/targets').catch(() => ({})),
        api.get('/api/students').catch(() => ({}))
      ])
      this.setData({
        dashboard,
        counts: {
          classes: (targets.classes || []).length,
          oneToOnes: (targets.one_to_one_students || []).length,
          locations: (targets.locations || []).length,
          students: (students.items || []).length
        }
      })
    } catch (error) {
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  openPage(event) {
    wx.navigateTo({ url: event.currentTarget.dataset.url })
  }
})
