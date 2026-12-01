const pageShare = require('../../utils/page-share')

const format = require('../../utils/format')
const tabbar = require('../../utils/tabbar')
const api = require('../../utils/api')
const teacherDisplayName = require('../../utils/teacher-display-name')

function formatDisplayTitle(user) {
  const raw = String((user && user.display_name) || '').trim()
  if (!raw || raw === 'review_teacher' || raw === 'demo_teacher') {
    return user && user.role === 'teacher' ? '演示老师' : '我的账号'
  }
  if (raw === 'review_student' || raw === 'demo_student') {
    return '演示学生'
  }
  return raw
}

Page({
  behaviors: [pageShare],
  data: {
    user: {},
    displayTitle: '你好',
    initials: '智',
    isTeacher: false,
    isGuardian: false,
    isDemo: false,
    canChangeDisplayName: false,
    sectionLabel: '我的学习',
    stats: {
      classes: 0,
      oneToOnes: 0,
      students: 0,
      monthLessons: 0
    },
    guardianTeachers: [],
    showSwitchPanel: false,
    switchChoices: [],
    switchTicket: '',
    switching: false,
    showRenamePanel: false,
    displayNameDraft: '',
    renaming: false,
    showGuideSheet: false,
    savedSwitchAccounts: []
  },

  onShow() {
    tabbar.select(this, 3)
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const baseUser = app.globalData.user || {}
    const user = teacherDisplayName.apply(baseUser)
    if (user.display_name !== baseUser.display_name) {
      app.setSession(app.globalData.token, user)
    }
    const isTeacher = user.role === 'teacher'
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    const isDemo = Boolean(user.demo_mode)
    const currentKey = String(user.username || '').trim().toLowerCase()
    const savedSwitchAccounts =
      !isDemo && typeof app.getSavedAccounts === 'function'
        ? app.getSavedAccounts().filter((item) => item.key !== currentKey)
        : []
    this.setData({
      user,
      displayTitle: formatDisplayTitle(user),
      initials: format.initials(formatDisplayTitle(user)),
      isTeacher,
      isGuardian,
      isDemo,
      savedSwitchAccounts,
      canChangeDisplayName: teacherDisplayName.canChange(user),
      sectionLabel: isTeacher ? '教学工作台' : isGuardian ? '常用功能' : '我的学习'
    })
    apiRefreshProfile()
    if (isTeacher) {
      this.loadTeacherStats()
    } else if (typeof api.getGuardianTeachers === 'function') {
      this.setData({
        guardianTeachers: api.getGuardianTeachers(user)
      })
    }
  },

  switchSavedAccount(event) {
    const key = event.currentTarget.dataset.key
    const app = getApp()
    if (typeof app.switchSavedAccount === 'function') {
      app.switchSavedAccount(key)
    }
  },

  toggleTeacherVisibility(event) {
    const key = event.currentTarget.dataset.key
    const name = event.currentTarget.dataset.name || '该老师'
    const currentlyHidden = Boolean(event.currentTarget.dataset.hidden)
    if (typeof api.setGuardianTeacherHidden !== 'function') return
    const nextHidden = !currentlyHidden
    const updated = api.setGuardianTeacherHidden(key, nextHidden)
    if (wx.vibrateShort) {
      wx.vibrateShort({ type: 'light' })
    }
    this.setData({ guardianTeachers: updated })
    wx.showToast({
      title: nextHidden
        ? '已隐藏' + name + '的待上课程'
        : '已恢复显示' + name + '的课程',
      icon: 'none'
    })
  },

  async loadTeacherStats() {
    try {
      const [dashboard, targets, students] = await Promise.all([
        api.get('/api/dashboard').catch(() => ({})),
        api.get('/api/targets').catch(() => ({})),
        api.get('/api/students').catch(() => ({}))
      ])
      this.setData({
        stats: {
          classes: (targets.classes || []).length,
          oneToOnes: (targets.one_to_one_students || []).length,
          students: (students.items || []).length,
          monthLessons: Number(
            (dashboard.month && dashboard.month.total_lessons) || 0
          )
        }
      })
    } catch (e) {
      // 忽略统计加载错误
    }
  },

  openPage(event) {
    const url = event.currentTarget.dataset.url
    if (url) wx.navigateTo({ url })
  },

  openManage() {
    wx.navigateTo({ url: '/pages/manage/manage' })
  },

  openPassword() {
    wx.navigateTo({ url: '/pages/password/password' })
  },

  openRenamePanel() {
    if (!this.data.canChangeDisplayName) return
    this.setData({
      showRenamePanel: true,
      displayNameDraft: this.data.user.display_name || ''
    })
  },

  closeRenamePanel() {
    if (this.data.renaming) return
    this.setData({
      showRenamePanel: false,
      displayNameDraft: ''
    })
  },

  onDisplayNameInput(event) {
    this.setData({ displayNameDraft: event.detail.value })
  },

  async saveDisplayName() {
    if (this.data.renaming) return
    const displayName = String(this.data.displayNameDraft || '').trim()
    if (!displayName) {
      wx.showToast({ title: '请填写显示姓名', icon: 'none' })
      return
    }
    if (displayName.length > 20) {
      wx.showToast({ title: '显示姓名不能超过 20 个字', icon: 'none' })
      return
    }
    this.setData({ renaming: true })
    const baseUser = getApp().globalData.user || this.data.user
    try {
      const result = await api.put('/api/account/display-name', {
        display_name: displayName
      })
      teacherDisplayName.forget(baseUser)
      const user = {
        ...baseUser,
        display_name: result.display_name
      }
      getApp().setSession(getApp().globalData.token, user)
      this.setData({
        user,
        displayTitle: formatDisplayTitle(user),
        initials: format.initials(formatDisplayTitle(user)),
        showRenamePanel: false,
        displayNameDraft: ''
      })
      wx.showToast({ title: '姓名已更新', icon: 'success' })
    } catch (error) {
      if (
        teacherDisplayName.canChange(baseUser) &&
        teacherDisplayName.isEndpointUnavailable(error)
      ) {
        teacherDisplayName.remember(baseUser, displayName)
        const user = {
          ...baseUser,
          display_name: displayName
        }
        getApp().setSession(getApp().globalData.token, user)
        this.setData({
          user,
          displayTitle: formatDisplayTitle(user),
          initials: format.initials(formatDisplayTitle(user)),
          showRenamePanel: false,
          displayNameDraft: ''
        })
        wx.showToast({ title: '姓名已保存', icon: 'success' })
        return
      }
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ renaming: false })
    }
  },

  openAgreement() {
    wx.navigateTo({ url: '/pages/agreement/agreement' })
  },

  openGuideSheet() {
    this.setData({ showGuideSheet: true })
  },

  closeGuideSheet() {
    this.setData({ showGuideSheet: false })
  },

  restoreHomeGuide() {
    const key =
      'zhiflow_guide_dismissed_' + (this.data.isTeacher ? 'teacher' : 'parent')
    try {
      if (wx.removeStorageSync) wx.removeStorageSync(key)
    } catch (e) {
      // ignore
    }
    this.setData({ showGuideSheet: false })
    wx.switchTab({ url: '/pages/home/home' })
  },

  openPrivacy() {
    wx.navigateTo({ url: '/pages/privacy/privacy' })
  },

  openTeacherProfile() {
    const user = this.data.user || {}
    if (this.data.isDemo) {
      wx.navigateTo({
        url: '/pages/teacher-profile/teacher-profile?demo=1'
      })
      return
    }
    if (this.data.isTeacher) {
      wx.navigateTo({
        url:
          '/pages/teacher-profile/teacher-profile?teacher=' +
          encodeURIComponent(user.username)
      })
      return
    }
    const teacherUsername = user.teacher_username || 'teacher'
    wx.navigateTo({
      url:
        '/pages/teacher-profile/teacher-profile?teacher=' +
        encodeURIComponent(teacherUsername)
    })
  },

  openSemesterReport() {
    const studentId = this.data.user && this.data.user.student_id
    if (!studentId) {
      wx.showToast({ title: '还没有绑定学生', icon: 'none' })
      return
    }
    wx.navigateTo({
      url: '/pages/semester-report/semester-report?studentId=' + studentId
    })
  },

  async switchIdentity() {
    if (this.data.switching) return
    if (this.data.isDemo) {
      wx.showModal({
        title: '演示模式',
        content:
          '演示端暂不支持切换孩子或老师，正式账号绑定多个身份后可在这里切换。',
        showCancel: false,
        confirmText: '知道了',
        confirmColor: '#177A4B'
      })
      return
    }
    this.setData({ switching: true })
    try {
      const code = await new Promise((resolve, reject) => {
        wx.login({
          success(result) {
            if (result.code) resolve(result.code)
            else reject(new Error('微信登录没有返回凭证'))
          },
          fail() {
            reject(new Error('微信登录失败，请重试'))
          }
        })
      })
      const result = await api.wechatLogin(code)
      if (result && result.select_required) {
        this.setData({
          showSwitchPanel: true,
          switchChoices: result.choices || [],
          switchTicket: result.select_ticket || ''
        })
        return
      }
      if (result && result.bind_required) {
        wx.showToast({ title: '当前微信还没有绑定账号', icon: 'none' })
        return
      }
      getApp().setSession(result.token, result.user)
      wx.switchTab({ url: '/pages/home/home' })
    } catch (error) {
      wx.showToast({ title: error.message || '切换失败', icon: 'none' })
    } finally {
      this.setData({ switching: false })
    }
  },

  closeSwitchPanel() {
    this.setData({
      showSwitchPanel: false,
      switchChoices: [],
      switchTicket: ''
    })
  },

  noop() {},

  async selectIdentity(event) {
    if (this.data.switching) return
    const choiceId = event.currentTarget.dataset.id
    if (!choiceId || !this.data.switchTicket) return
    this.setData({ switching: true })
    try {
      const result = await api.selectWechatAccount(
        this.data.switchTicket,
        choiceId
      )
      if (typeof api.syncSameChildWechatChoices === 'function') {
        await api.syncSameChildWechatChoices(
          this.data.switchTicket,
          choiceId,
          this.data.switchChoices
        )
      }
      getApp().setSession(result.token, result.user)
      this.closeSwitchPanel()
      wx.switchTab({ url: '/pages/home/home' })
    } catch (error) {
      wx.showToast({ title: error.message || '切换失败', icon: 'none' })
    } finally {
      this.setData({ switching: false })
    }
  },

  logout() {
    wx.showModal({
      title: '退出登录',
      content: '确认退出当前账号吗？',
      confirmText: '退出',
      confirmColor: '#b33b3b',
      success(result) {
        if (!result.confirm) return
        getApp().setSession('', null)
        wx.reLaunch({ url: '/pages/login/login' })
      }
    })
  }
})

async function apiRefreshProfile() {
  const api = require('../../utils/api')
  try {
    const serverUser = await api.get('/api/me')
    const user = teacherDisplayName.apply(serverUser)
    const app = getApp()
    app.setSession(app.globalData.token, user)
    const current = getCurrentPages()[getCurrentPages().length - 1]
    if (current && current.setData) {
      current.setData({
        user,
        displayTitle: formatDisplayTitle(user),
        initials: format.initials(formatDisplayTitle(user)),
        isTeacher: user.role === 'teacher',
        isGuardian:
          user.role === 'student' &&
          user.login_method === 'wechat_guardian',
        canChangeDisplayName: teacherDisplayName.canChange(user),
        sectionLabel:
          user.role === 'teacher'
            ? '教学工作台'
            : user.login_method === 'wechat_guardian'
              ? '常用功能'
              : '我的学习'
      })
    }
  } catch (error) {
    // 页面已有本地账号信息；网络失败时不打断使用。
  }
}
