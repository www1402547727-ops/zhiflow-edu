const api = require('../../utils/api')
const format = require('../../utils/format')
const profileUtil = require('../../utils/teacher-public-profile')

Page({
  data: {
    profile: profileUtil.normalize({}),
    initials: '师',
    isOwner: false,
    canEdit: false,
    isDemo: false,
    isGuardian: false,
    subjectDraft: '',
    introDraft: '',
    wechatEnabledDraft: false,
    wechatDraft: '',
    saving: false
  },

  onLoad(options) {
    if (wx.showShareMenu) {
      wx.showShareMenu({
        menus: ['shareAppMessage', 'shareTimeline']
      })
    }
    const query = options || {}
    const app = getApp()
    const user = (app && app.globalData && app.globalData.user) || {}
    const isTeacher = user.role === 'teacher'
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    const demoMode =
      query.demo === '1' ||
      (Boolean(user.demo_mode) && (isTeacher || isGuardian))
    const hasSharedProfile = Boolean(query.name)

    let profile
    let isOwner = false
    if (demoMode) {
      profile = profileUtil.normalize(profileUtil.DEMO_PROFILE)
    } else if (hasSharedProfile) {
      profile = profileUtil.fromQuery(query)
    } else if (isTeacher) {
      profile = profileUtil.loadForTeacher(
        user.username,
        user.display_name || profileUtil.nameFromAccount(user.username)
      )
      isOwner = true
    } else {
      const teacherUsername =
        query.teacher || user.teacher_username || 'teacher'
      profile = profileUtil.loadForTeacher(
        teacherUsername,
        user.teacher_display_name ||
          profileUtil.nameFromAccount(teacherUsername)
      )
    }

    this.setData({
      profile,
      initials: format.initials(profile.name),
      isOwner,
      canEdit: isOwner && !demoMode,
      isDemo: demoMode,
      isGuardian,
      subjectDraft: profile.subject,
      introDraft: profile.intro,
      wechatEnabledDraft: profile.wechatEnabled,
      wechatDraft: profile.wechat
    })

    if (!profile.subject && !demoMode) {
      this.inferSubject()
    }
  },

  async inferSubject() {
    const app = getApp()
    if (!app || !app.globalData || !app.globalData.token) return
    try {
      const home = await api.get('/api/home')
      const courses = (home && home.courses) || []
      const subject = courses
        .map((course) => String(course.subject || '').trim())
        .find(Boolean)
      if (!subject || this.data.profile.subject) return
      const profile = {
        ...this.data.profile,
        subject
      }
      this.setData({
        profile,
        subjectDraft: subject
      })
    } catch (error) {
      // 科目只是名片补充信息，接口不可用时仍可查看和分享。
    }
  },

  onSubjectInput(event) {
    this.setData({ subjectDraft: event.detail.value })
  },

  onIntroInput(event) {
    this.setData({ introDraft: event.detail.value })
  },

  onWechatInput(event) {
    this.setData({ wechatDraft: event.detail.value })
  },

  onWechatToggle(event) {
    this.setData({ wechatEnabledDraft: Boolean(event.detail.value) })
  },

  saveProfile() {
    if (!this.data.canEdit || this.data.saving) return
    const subject = String(this.data.subjectDraft || '').trim()
    const intro = String(this.data.introDraft || '').trim()
    const wechatEnabled = Boolean(this.data.wechatEnabledDraft)
    const wechat = String(this.data.wechatDraft || '').trim()
    if (!subject) {
      wx.showToast({ title: '请填写任教科目', icon: 'none' })
      return
    }
    if (wechatEnabled && !wechat) {
      wx.showToast({ title: '请填写公开微信号', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    const profile = profileUtil.saveForTeacher(this.data.profile.teacherUsername, {
      name: this.data.profile.name,
      subject,
      intro,
      wechatEnabled,
      wechat,
      demo: false
    })
    this.setData({
      profile,
      initials: format.initials(profile.name),
      saving: false,
      subjectDraft: profile.subject,
      introDraft: profile.intro,
      wechatEnabledDraft: profile.wechatEnabled,
      wechatDraft: profile.wechat
    })
    wx.showToast({ title: '名片已保存', icon: 'success' })
  },

  copyWechat() {
    const wechat = String(this.data.profile.wechat || '').trim()
    if (!this.data.profile.wechatEnabled || !wechat) return
    wx.setClipboardData({
      data: wechat,
      success() {
        wx.showToast({ title: '老师微信已复制', icon: 'success' })
      }
    })
  },

  onShareAppMessage() {
    const profile = this.data.profile
    return {
      title: profileUtil.shareTitle(profile),
      path: profileUtil.buildSharePath(profile),
      imageUrl: '/assets/share-cover.png'
    }
  },

  onShareTimeline() {
    const profile = this.data.profile
    return {
      title: profileUtil.shareTitle(profile),
      query: profileUtil.buildSharePath(profile).split('?')[1] || '',
      imageUrl: '/assets/share-cover.png'
    }
  }
})
