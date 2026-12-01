const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    id: 0,
    exam: {},
    students: [],
    focusIndex: -1,
    loading: true,
    saving: false,
    dirtyCount: 0
  },

  onLoad(options) {
    const app = getApp()
    if (!app.globalData.token || !app.globalData.user || app.globalData.user.role !== 'teacher') {
      wx.showToast({ title: '仅老师可以录入成绩', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 400)
      return
    }
    this.setData({ id: Number(options.id || 0) })
    this.load()
  },

  async load() {
    try {
      const data = await api.get('/api/grades/' + this.data.id)
      const students = (data.students || []).map((item, index) => ({
        ...item,
        index,
        classesText: (item.classes || []).join('、'),
        scoreText:
          item.score === null || item.score === undefined ? '' : String(item.score),
        editStatus: item.status || '未录入',
        changed: false
      }))
      const focusIndex = students.findIndex((item) => item.editStatus === '未录入')
      this.setData({
        exam: data.exam || {},
        students,
        focusIndex: focusIndex < 0 ? 0 : focusIndex,
        loading: false,
        dirtyCount: 0
      })
      wx.setNavigationBarTitle({ title: (data.exam && data.exam.name) || '连续录分' })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onScoreInput(event) {
    const index = Number(event.currentTarget.dataset.index)
    const value = String(event.detail.value || '').replace(/[^\d.]/g, '')
    const patch = {}
    patch['students[' + index + '].scoreText'] = value
    patch['students[' + index + '].editStatus'] = value === '' ? '未录入' : '已录入'
    patch['students[' + index + '].changed'] = true
    this.setData(patch)
    this.refreshDirty()
  },

  chooseStatus(event) {
    const index = Number(event.currentTarget.dataset.index)
    const status = event.currentTarget.dataset.status
    const patch = {}
    patch['students[' + index + '].editStatus'] = status
    patch['students[' + index + '].scoreText'] = status === '缺考' ? '' : this.data.students[index].scoreText
    patch['students[' + index + '].changed'] = true
    this.setData(patch, () => {
      this.refreshDirty()
      if (status !== '缺考') this.focusNext(index)
    })
  },

  focusNext(index) {
    const next = Math.min(Number(index) + 1, this.data.students.length - 1)
    this.setData({ focusIndex: next })
  },

  onConfirm(event) {
    const index = Number(event.currentTarget.dataset.index)
    this.focusNext(index)
  },

  refreshDirty() {
    this.setData({
      dirtyCount: this.data.students.filter((item) => item.changed).length
    })
  },

  async saveAll() {
    if (this.data.saving) return
    if (!this.data.dirtyCount) {
      wx.showToast({ title: '没有需要保存的改动', icon: 'none' })
      return
    }
    const invalid = this.data.students.find(
      (item) =>
        item.changed &&
        item.editStatus === '已录入' &&
        String(item.scoreText || '').trim() === ''
    )
    if (invalid) {
      wx.showToast({ title: invalid.name + ' 还缺分数', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    try {
      const changes = this.data.students
        .filter((item) => item.changed)
        .map((item) => ({
          student_id: Number(item.id),
          status: item.editStatus,
          score:
            item.editStatus === '已录入' ? String(item.scoreText).trim() : null
        }))
      const result = await api.post('/api/grades/' + this.data.id + '/batch', {
        changes
      })
      wx.showToast({
        title:
          '已保存 ' +
          Number((result && result.saved) || changes.length) +
          ' 人',
        icon: 'success'
      })
      this.setData({ dirtyCount: 0 })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
