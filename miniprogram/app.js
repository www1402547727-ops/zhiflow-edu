const config = require('./config')
const teacherDisplayName = require('./utils/teacher-display-name')

function isInsecureLocalApi(url) {
  const value = String(url || '').trim()
  return (
    /^http:\/\//i.test(value) ||
    /^https?:\/\/(?:127(?:\.\d{1,3}){3}|localhost|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?::\d+)?(?:[/?#]|$)/i.test(
      value
    )
  )
}

App({
  globalData: {
    apiBaseUrl: config.apiBaseUrl,
    token: '',
    user: null
  },

  onLaunch() {
    this.globalData.token = wx.getStorageSync('token') || ''
    this.globalData.user = teacherDisplayName.apply(wx.getStorageSync('user') || null)
    const savedApi = wx.getStorageSync('apiBaseUrl')
    const configIsProduction = /^https:\/\//i.test(String(config.apiBaseUrl || '').trim())
    if (savedApi && (!configIsProduction || !isInsecureLocalApi(savedApi))) {
      this.globalData.apiBaseUrl = savedApi
    } else if (savedApi) {
      wx.removeStorageSync('apiBaseUrl')
    }
  },

  setSession(token, user) {
    this.globalData.token = token || ''
    this.globalData.user = user ? teacherDisplayName.apply(user) : null
    if (token) {
      wx.setStorageSync('token', token)
      wx.setStorageSync('user', user || null)
      if (user && !user.demo_mode && user.username) {
        this._upsertSavedAccount(token, user)
      }
    } else {
      wx.removeStorageSync('token')
      wx.removeStorageSync('user')
    }
  },

  _upsertSavedAccount(token, user) {
    const key = String(user.username || '').trim().toLowerCase()
    if (!key) return
    const list = this.getSavedAccounts().filter((item) => item.key !== key)
    list.unshift({
      key,
      username: String(user.username || ''),
      role_label: String(user.role_label || ''),
      is_platform_admin: Boolean(user.is_platform_admin),
      token,
      user
    })
    wx.setStorageSync('saved_sessions', list.slice(0, 6))
  },

  removeSavedAccount(key) {
    const target = String(key || '').trim().toLowerCase()
    const list = this.getSavedAccounts().filter((item) => item.key !== target)
    wx.setStorageSync('saved_sessions', list)
  },

  getSavedAccounts() {
    try {
      const raw = wx.getStorageSync('saved_sessions')
      return Array.isArray(raw) ? raw.filter((item) => item && item.key && item.token && item.user) : []
    } catch (e) {
      return []
    }
  },

  switchSavedAccount(key) {
    const target = String(key || '').trim().toLowerCase()
    const found = this.getSavedAccounts().find((item) => item.key === target)
    if (!found) return false
    this.setSession(found.token, found.user)
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    if (found.user && found.user.is_platform_admin) {
      wx.reLaunch({ url: '/pages/admin-teachers/admin-teachers' })
    } else {
      wx.switchTab({ url: '/pages/home/home' })
    }
    return true
  }
})
