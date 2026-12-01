const pageShare = require('../../utils/page-share')

Page({
  behaviors: [pageShare],
  data: {
    customerWechat: 'mi0_0nt',
    replyTime: '24 小时内'
  },

  copyWechat() {
    const customerWechat = String(this.data.customerWechat || '').trim()
    if (!customerWechat) {
      wx.showModal({
        title: '请先联系客服',
        content: '客服微信号还未配置，请直接点击“联系客服”。',
        showCancel: false,
        confirmColor: '#177A4B'
      })
      return
    }
    wx.setClipboardData({
      data: customerWechat,
      success() {
        wx.showToast({ title: '客服微信号已复制', icon: 'success' })
      }
    })
  }
})
