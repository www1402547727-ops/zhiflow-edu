const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const config = require('../../config')

function isProductionApi(url) {
  const value = String(url || '').trim()
  if (!/^https:\/\//i.test(value)) return false
  return !/^https:\/\/(?:127\.0\.0\.1|localhost|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/i.test(
    value
  )
}

function getWechatCode() {
  return new Promise((resolve, reject) => {
    wx.login({
      success(result) {
        if (result.code) {
          resolve(result.code)
        } else {
          reject(new Error('微信登录没有返回凭证，请重试'))
        }
      },
      fail() {
        reject(new Error('微信登录失败，请重试'))
      }
    })
  })
}

function safeRedirect(value) {
  let path = ''
  try {
    path = decodeURIComponent(String(value || ''))
  } catch (error) {
    return ''
  }
  if (
    !/^\/pages\/feedback-detail\/feedback-detail\?courseId=[1-9]\d*$/.test(
      path
    )
  ) {
    return ''
  }
  return path
}

Page({
  behaviors: [pageShare],
  data: {
    username: '',
    password: '',
    apiBase: '',
    showServer: true,
    showServerEntry: true,
    loading: false,
    demoLoading: '',
    wechatLoading: false,
    bindRequired: false,
    bindTicket: '',
    bindCode: '',
    invitePreview: null,
    profileOptions: [],
    profileLabels: [],
    profileIndex: 0,
    selectedProfileId: null,
    selectedProfileLabel: '',
    createNewChild: false,
    showAccountBind: false,
    teacherDisplayName: '',
    selectRequired: false,
    selectTicket: '',
    accountChoices: [],
    bindUsername: '',
    bindPassword: '',
    redirectUrl: '',
    error: ''
  },

  onLoad(options) {
    const app = getApp()
    const redirectUrl = safeRedirect(options && options.redirect)
    if (app.globalData.token) {
      if (redirectUrl) {
        wx.reLaunch({ url: redirectUrl })
        return
      }
      wx.switchTab({ url: '/pages/home/home' })
      return
    }
    this.setData({
      apiBase: api.apiBaseUrl(),
      showServerEntry: !isProductionApi(config.apiBaseUrl),
      bindCode: String((options && options.invite) || '').toUpperCase(),
      redirectUrl
    })
  },

  onUnload() {
    if (this._brandTapTimer) clearTimeout(this._brandTapTimer)
  },

  onUsername(event) {
    this.setData({ username: event.detail.value, error: '' })
  },

  onPassword(event) {
    this.setData({ password: event.detail.value, error: '' })
  },

  onBindCode(event) {
    this.setData({
      bindCode: String(event.detail.value || '').toUpperCase(),
      invitePreview: null,
      error: ''
    })
  },

  onApiBase(event) {
    this.setData({ apiBase: event.detail.value })
  },

  toggleServer() {
    this.setData({ showServer: !this.data.showServer })
  },

  onBrandTap() {
    this._brandTapCount = Number(this._brandTapCount || 0) + 1
    if (this._brandTapTimer) clearTimeout(this._brandTapTimer)
    if (this._brandTapCount >= 5) {
      this._brandTapCount = 0
      this.setData({ showServerEntry: true, showServer: true })
      return
    }
    this._brandTapTimer = setTimeout(() => {
      this._brandTapCount = 0
      this._brandTapTimer = null
    }, 900)
  },

  toggleAccountBind() {
    this.setData({ showAccountBind: !this.data.showAccountBind, error: '' })
  },

  applyApiBase() {
    const apiBase = this.data.apiBase.trim().replace(/\/+$/, '')
    if (!/^https?:\/\//i.test(apiBase)) {
      this.setData({ error: '服务器地址需要以 http:// 或 https:// 开头' })
      return false
    }
    const app = getApp()
    app.globalData.apiBaseUrl = apiBase
    wx.setStorageSync('apiBaseUrl', apiBase)
    return true
  },

  finishLogin(result) {
    const app = getApp()
    if (!result || !result.token || !result.user) {
      throw new Error('登录返回内容不完整')
    }
    app.setSession(result.token, result.user)
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    if (result.user.must_change_password) {
      wx.redirectTo({ url: '/pages/password/password?force=1' })
    } else if (result.user.is_platform_admin) {
      wx.reLaunch({ url: '/pages/admin-teachers/admin-teachers' })
    } else if (this.data.redirectUrl) {
      wx.reLaunch({ url: this.data.redirectUrl })
    } else {
      wx.switchTab({ url: '/pages/home/home' })
    }
  },

  async handleWechatResult(result) {
    if (result && result.select_required) {
      const choices = result.choices || []
      const guardianChoices = choices.filter((c) => c.kind === 'guardian')
      const allHaveProfileId =
        guardianChoices.length > 0 &&
        guardianChoices.every((c) => Number(c.profile_id) > 0)
      const uniqueProfileIds = new Set(
        guardianChoices.map((c) => Number(c.profile_id))
      )
      // 只有当所有关联项都具备后台唯一学生档案 ID (profile_id) 且属于同一个孩子时，才自动合流登录
      if (
        allHaveProfileId &&
        guardianChoices.length === choices.length &&
        guardianChoices.length > 1 &&
        uniqueProfileIds.size === 1
      ) {
        try {
          const primaryChoice = guardianChoices[0]
          const loginRes = await api.selectWechatAccount(
            result.select_ticket,
            primaryChoice.id
          )
          if (typeof api.syncSameChildWechatChoices === 'function') {
            await api.syncSameChildWechatChoices(
              result.select_ticket,
              primaryChoice.id,
              choices
            )
          }
          this.finishLogin(loginRes)
          return
        } catch (err) {
          this.setData({
            selectRequired: true,
            selectTicket: result.select_ticket || '',
            accountChoices: choices,
            bindRequired: false,
            invitePreview: null,
            error: (err && err.message) || '自动加载多科目账号失败，请手动选择'
          })
          return
        }
      }
      this.setData({
        selectRequired: true,
        selectTicket: result.select_ticket || '',
        accountChoices: choices,
        bindRequired: false,
        invitePreview: null,
        error: ''
      })
      return
    }
    if (result && result.bind_required) {
      this.setData({
        bindRequired: true,
        bindTicket: result.bind_ticket || '',
        selectRequired: false,
        invitePreview: null,
        error: ''
      })
      return
    }
    this.finishLogin(result)
  },

  onBindUsername(event) {
    this.setData({ bindUsername: event.detail.value, error: '' })
  },

  onBindPassword(event) {
    this.setData({ bindPassword: event.detail.value, error: '' })
  },

  onTeacherDisplayName(event) {
    this.setData({ teacherDisplayName: event.detail.value, error: '' })
  },

  onProfileChange(event) {
    const index = Number(event.detail.value)
    const profile = this.data.profileOptions[index]
    this.setData({
      profileIndex: index,
      selectedProfileId: profile ? profile.id : null,
      selectedProfileLabel: this.data.profileLabels[index] || ''
    })
  },

  onToggleCreateNew(event) {
    this.setData({
      createNewChild: Boolean(event.detail.value),
      error: ''
    })
  },

  cancelWechatBind() {
    this.setData({
      bindRequired: false,
      bindTicket: '',
      bindUsername: '',
      bindPassword: '',
      invitePreview: null,
      profileOptions: [],
      profileLabels: [],
      profileIndex: 0,
      selectedProfileId: null,
      selectedProfileLabel: '',
      createNewChild: false,
      showAccountBind: false,
      teacherDisplayName: '',
      selectRequired: false,
      selectTicket: '',
      accountChoices: [],
      error: ''
    })
  },

  async wechatLogin() {
    if (this.data.loading || this.data.wechatLoading) return
    if (!this.applyApiBase()) return
    this.setData({
      wechatLoading: true,
      error: '',
      bindRequired: false,
      selectRequired: false,
      invitePreview: null
    })
    try {
      const code = await getWechatCode()
      const result = await api.wechatLogin(code)
      await this.handleWechatResult(result)
    } catch (error) {
      this.setData({ error: error.message || '微信登录失败' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async enterDemo(event) {
    if (this.data.loading || this.data.wechatLoading || this.data.demoLoading) return
    if (!this.applyApiBase()) return
    const role = event.currentTarget.dataset.role
    this.setData({ demoLoading: role, error: '' })
    try {
      const result = await api.demoLogin(role)
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '体验入口暂时不可用' })
    } finally {
      this.setData({ demoLoading: '' })
    }
  },

  openAgreement() {
    wx.navigateTo({ url: '/pages/agreement/agreement' })
  },

  openPrivacy() {
    wx.navigateTo({ url: '/pages/privacy/privacy' })
  },

  openApply() {
    wx.navigateTo({ url: '/pages/apply/apply' })
  },

  async previewGuardianInvite() {
    if (this.data.loading || this.data.wechatLoading) return
    const code = String(this.data.bindCode || '').trim()
    if (!this.data.bindTicket) {
      this.setData({ error: '微信绑定已失效，请重新发起微信登录' })
      return
    }
    if (!code) {
      this.setData({ error: '请输入老师发给您的绑定码' })
      return
    }
    this.setData({ wechatLoading: true, error: '', invitePreview: null })
    try {
      const preview = await api.previewGuardianInvite(
        this.data.bindTicket,
        code
      )
      const profiles = preview.profiles || []
      const suggested = Number(preview.suggested_profile_id || 0)
      let profileIndex = profiles.findIndex(
        (item) => Number(item.id) === suggested
      )
      if (profileIndex < 0) profileIndex = 0
      const selected = profiles[profileIndex]
      const labels = profiles.map(
        (item) =>
          item.display_name +
          (item.grade ? ' · ' + item.grade : '') +
          (item.school ? ' · ' + item.school : '')
      )
      this.setData({
        invitePreview: preview,
        profileOptions: profiles,
        profileLabels: labels,
        profileIndex,
        selectedProfileId: selected ? selected.id : null,
        selectedProfileLabel: labels[profileIndex] || '',
        createNewChild: false
      })
    } catch (error) {
      this.setData({ error: error.message || '绑定码验证失败' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async acceptGuardianInvite() {
    if (this.data.loading || this.data.wechatLoading) return
    const preview = this.data.invitePreview
    if (!preview) {
      this.setData({ error: '请先验证绑定码' })
      return
    }
    const options = { createNew: this.data.createNewChild }
    if (
      preview.requires_profile_choice &&
      !this.data.createNewChild &&
      this.data.selectedProfileId
    ) {
      options.profileId = this.data.selectedProfileId
    }
    this.setData({ wechatLoading: true, error: '' })
    try {
      const result = await api.acceptGuardianInvite(
        this.data.bindTicket,
        String(this.data.bindCode || '').trim(),
        options
      )
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '绑定失败' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async selectAccount(event) {
    if (this.data.loading || this.data.wechatLoading) return
    const choiceId = event.currentTarget.dataset.id
    if (!this.data.selectTicket || !choiceId) return
    this.setData({ wechatLoading: true, error: '' })
    try {
      const result = await api.selectWechatAccount(
        this.data.selectTicket,
        choiceId
      )
      if (typeof api.syncSameChildWechatChoices === 'function') {
        await api.syncSameChildWechatChoices(
          this.data.selectTicket,
          choiceId,
          this.data.accountChoices
        )
      }
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '账号选择失败' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async bindWechat() {
    if (this.data.loading || this.data.wechatLoading) return
    const username = this.data.bindUsername.trim()
    const password = this.data.bindPassword
    if (!this.data.bindTicket) {
      this.setData({ error: '微信绑定已失效，请重新发起微信登录' })
      return
    }
    if (!username || !password) {
      this.setData({ error: '请输入现有账号和密码完成绑定' })
      return
    }
    this.setData({ wechatLoading: true, error: '' })
    try {
      const result = await api.post('/api/auth/wechat/bind', {
        bind_ticket: this.data.bindTicket,
        username,
        password
      })
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '绑定失败' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async registerWechatTeacher() {
    if (this.data.loading || this.data.wechatLoading) return
    if (!this.data.bindTicket) {
      this.setData({ error: '微信登录状态已过期，请重新点击微信一键登录' })
      return
    }
    this.setData({ wechatLoading: true, error: '' })
    try {
      const result = await api.registerWechatTeacher(
        this.data.bindTicket,
        this.data.teacherDisplayName
      )
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '开通失败，请重试' })
    } finally {
      this.setData({ wechatLoading: false })
    }
  },

  async submit() {
    if (this.data.loading) return
    const username = this.data.username.trim()
    const password = this.data.password
    if (!username || !password) {
      this.setData({ error: '请输入账号和密码' })
      return
    }
    if (!this.applyApiBase()) return
    this.setData({ loading: true, error: '' })
    try {
      const result = await api.login(username, password)
      this.finishLogin(result)
    } catch (error) {
      this.setData({ error: error.message || '登录失败' })
    } finally {
      this.setData({ loading: false })
    }
  }
})
