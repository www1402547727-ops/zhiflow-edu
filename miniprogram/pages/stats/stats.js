const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

Page({
  behaviors: [pageShare],
  data: {
    month: format.localDate().slice(0, 7),
    metrics: {},
    classes: [],
    locations: [],
    details: [],
    oneToOnes: [],
    working: false
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const data = await api.get(
        '/api/stats?month=' + encodeURIComponent(this.data.month)
      )
      this.setData({
        metrics: data.metrics || {},
        classes: data.classes || [],
        locations: data.locations || [],
        details: data.location_details || [],
        oneToOnes: data.one_to_one_students || []
      })
    } catch (error) {
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  chooseMonth(event) {
    this.setData({ month: event.detail.value.slice(0, 7) })
    this.load()
  },

  settle(event) {
    const location = this.data.locations[Number(event.currentTarget.dataset.index)]
    wx.showModal({
      title: location.settled_at ? '重新结算' : '确认结算',
      content:
        location.location_name +
        '：班课 ' +
        location.class_count +
        ' 节，一对一 ' +
        location.one_count +
        ' 节。这里只记录结算快照，不计算工资。',
      confirmText: '确认',
      confirmColor: '#176b45',
      success: async (result) => {
        if (!result.confirm) return
        this.setData({ working: true })
        try {
          await api.post('/api/stats/settle', {
            month: this.data.month,
            location_id: location.location_id
          })
          wx.showToast({ title: '已结算', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '结算失败', icon: 'none' })
        } finally {
          this.setData({ working: false })
        }
      }
    })
  },

  undoSettle(event) {
    const location = this.data.locations[Number(event.currentTarget.dataset.index)]
    wx.showModal({
      title: '撤销结算',
      content: '撤销后该地点本月显示为未结算，课程记录不会受影响。',
      confirmText: '撤销',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        this.setData({ working: true })
        try {
          await api.remove(
            '/api/stats/settle?month=' +
              encodeURIComponent(this.data.month) +
              '&location_id=' +
              location.location_id
          )
          wx.showToast({ title: '已撤销', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '撤销失败', icon: 'none' })
        } finally {
          this.setData({ working: false })
        }
      }
    })
  }
})
