const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    force: false,
    currentPassword: '',
    newPassword: '',
    confirmPassword: '',
    saving: false
  },

  onLoad(options) {
    this.setData({ force: options.force === '1' })
    if (options.force === '1') {
      wx.setNavigationBarTitle({ title: '首次登录修改密码' })
    }
  },

  onInput(event) {
    this.setData({ [event.currentTarget.dataset.field]: event.detail.value })
  },

  async save() {
    if (String(this.data.newPassword || '').length < 8) {
      wx.showToast({ title: '新密码至少 8 位', icon: 'none' })
      return
    }
    if (this.data.newPassword !== this.data.confirmPassword) {
      wx.showToast({ title: '两次输入的新密码不一致', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    try {
      await api.post('/api/account/password', {
        current_password: this.data.currentPassword,
        new_password: this.data.newPassword
      })
      const app = getApp()
      app.setSession(app.globalData.token, {
        ...(app.globalData.user || {}),
        must_change_password: false
      })
      wx.showModal({
        title: '密码已修改',
        content: '下次登录请使用新密码。',
        showCancel: false,
        success: () => {
          if (this.data.force) {
            wx.switchTab({ url: '/pages/home/home' })
          } else {
            wx.navigateBack()
          }
        }
      })
    } catch (error) {
      wx.showToast({ title: error.message || '修改失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
