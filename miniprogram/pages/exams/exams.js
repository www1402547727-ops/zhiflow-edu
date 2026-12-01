const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    items: [],
    categories: [],
    categoryName: '',
    loading: true
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const data = await api.get('/api/exams')
      this.setData({
        items: data.items || [],
        categories: data.categories || [],
        loading: false
      })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onCategoryInput(event) {
    this.setData({ categoryName: event.detail.value })
  },

  async addCategory() {
    const name = String(this.data.categoryName || '').trim()
    if (!name) {
      wx.showToast({ title: '请填写分类名称', icon: 'none' })
      return
    }
    try {
      await api.post('/api/exam-categories', { name })
      this.setData({ categoryName: '' })
      wx.showToast({ title: '分类已添加', icon: 'success' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '添加失败', icon: 'none' })
    }
  },

  deleteCategory(event) {
    const id = event.currentTarget.dataset.id
    const name = event.currentTarget.dataset.name
    wx.showModal({
      title: '删除分类',
      content: '只有没有关联考试的分类可以删除。确认删除“' + name + '”？',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.remove('/api/exam-categories/' + id)
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  },

  addExam() {
    wx.navigateTo({ url: '/pages/exam-edit/exam-edit' })
  },

  editExam(event) {
    wx.navigateTo({
      url: '/pages/exam-edit/exam-edit?id=' + event.currentTarget.dataset.id
    })
  },

  openGrade(event) {
    wx.navigateTo({
      url: '/pages/grade-detail/grade-detail?id=' + event.currentTarget.dataset.id
    })
  },

  deleteExam(event) {
    const id = event.currentTarget.dataset.id
    const name = event.currentTarget.dataset.name
    wx.showModal({
      title: '删除考试',
      content: '“' + name + '”已有成绩时不能删除，请先清理成绩。',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.remove('/api/exams/' + id)
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  }
})
