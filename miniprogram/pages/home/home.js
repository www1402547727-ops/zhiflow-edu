const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const countUp = require('../../utils/count-up')
const {
  demoCompletedCourses,
  demoGuardianFeedback
} = require('../../utils/demo-feedback')
const format = require('../../utils/format')
const tabbar = require('../../utils/tabbar')

function subjectClass(subject) {
  const text = String(subject || '')
  if (text.indexOf('数学') >= 0) return 'subject-math'
  if (text.indexOf('物理') >= 0) return 'subject-physics'
  if (text.indexOf('英语') >= 0) return 'subject-english'
  if (text.indexOf('语文') >= 0) return 'subject-chinese'
  if (text.indexOf('化学') >= 0) return 'subject-chemistry'
  if (text.indexOf('生物') >= 0) return 'subject-biology'
  return 'subject-other'
}

function feedbackAction(course) {
  const status = String(course.feedback_status || 'none')
  if (status === 'published') {
    return {
      feedbackActionLabel: '查看课堂反馈',
      feedbackActionClass: 'course-feedback-btn--published'
    }
  }
  if (status === 'draft') {
    return {
      feedbackActionLabel: '继续写反馈',
      feedbackActionClass: 'course-feedback-btn--draft'
    }
  }
  return {
    feedbackActionLabel: '写课堂反馈',
    feedbackActionClass: ''
  }
}

Page({
  behaviors: [pageShare],
  data: {
    user: {},
    home: {
      date_label: '',
      summary: {
        today_total: 0,
        today_pending: 0,
        month_class_lessons: 0,
        month_one_lessons: 0
      },
      courses: []
    },
    courses: [],
    allCourses: [],
    guardianTeachers: [],
    teacherFilter: 'all',
    demoPastCourses: [],
    recentGrades: [],
    skeletonCards: [1, 2, 3],
    loading: true,
    contentVisible: false,
    todayDisplay: 0,
    isTeacher: false,
    isGuardian: false,
    guardianUnbound: false,
    isDemo: false,
    guideDismissed: false,
    spaceLabel: '我的学习空间',
    latestFeedback: null,
    greeting: '你好',
    avatar: '智',
    navStatusBarHeight: 20,
    navBarHeight: 44,
    navTotalHeight: 64,
    homeTopPadding: 84
  },

  onLoad() {
    const windowInfo = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
    const menuRect = wx.getMenuButtonBoundingClientRect()
    const statusBarHeight = windowInfo.statusBarHeight || 20
    const menuGap = Math.max(menuRect.top - statusBarHeight, 6)
    const navBarHeight = menuRect.height + menuGap * 2
    this.setData({
      navStatusBarHeight: statusBarHeight,
      navBarHeight,
      navTotalHeight: statusBarHeight + navBarHeight,
      homeTopPadding: statusBarHeight + navBarHeight + 20
    })
  },

  onShow() {
    tabbar.select(this, 0)
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = app.globalData.user || {}
    const isTeacher = user.role === 'teacher'
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    if (user.is_platform_admin) {
      wx.reLaunch({ url: '/pages/admin-teachers/admin-teachers' })
      return
    }
    const guardianUnbound = isGuardian && !user.student_id
    const isDemo = Boolean(user.demo_mode)
    let guideDismissed = false
    try {
      guideDismissed = Boolean(
        wx.getStorageSync &&
          wx.getStorageSync('zhiflow_guide_dismissed_' + (isTeacher ? 'teacher' : 'parent'))
      )
    } catch (e) {
      guideDismissed = false
    }
    this.setData({
      user,
      isTeacher,
      isGuardian,
      guardianUnbound,
      isDemo,
      guideDismissed,
      homeTopPadding:
        Number(this.data.navTotalHeight || 64) + (isDemo && isTeacher ? 72 : 20),
      spaceLabel: isTeacher
        ? 'ZhiFlow 知序 · 教师端'
        : isGuardian
          ? 'ZhiFlow 知序 · 家长伴学'
          : 'ZhiFlow 知序 · 学习空间'
    })
    if (guardianUnbound) {
      this.setData({ loading: false, contentVisible: true })
      return
    }
    this.load({ keepContent: Boolean(this._hasLoaded) })
  },

  onPullDownRefresh() {
    this.load({ keepContent: true }).finally(() => wx.stopPullDownRefresh())
  },

  onUnload() {
    countUp.stopAll(this)
  },

  async load(options) {
    const keepContent = Boolean(options && options.keepContent)
    if (!keepContent) {
      this.setData({ loading: true, contentVisible: false })
    }
    try {
      const home = await api.get('/api/home')
      const allCourses = (home.courses || []).map((item) => ({
        ...item,
        statusClass: format.statusClass(item.status),
        subjectClass: subjectClass(item.subject),
        doneClass: item.status === '已上课' ? 'course-card--done' : '',
        ...feedbackAction(item)
      }))
      const guardianTeachers =
        typeof api.getGuardianTeachers === 'function'
          ? api.getGuardianTeachers(getApp().globalData.user)
          : []
      const activeTeacherFilter =
        this.data.teacherFilter !== 'all' &&
        guardianTeachers.some(
          (t) => t.key === this.data.teacherFilter && !t.hidden
        )
          ? this.data.teacherFilter
          : 'all'
      const courses =
        activeTeacherFilter === 'all'
          ? allCourses
          : allCourses.filter((c) => c.teacher_key === activeTeacherFilter)
      const recentGrades = (home.recent_grades || []).map((item) => ({
        ...item,
        score_text:
          item.score !== null && item.score !== undefined
            ? Number(item.score) + '/' + Number(item.full_score || 0)
            : item.status || '未录入'
      }))
      const hour = new Date().getHours()
      const greeting = hour < 11 ? '早上好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好'
      const user = getApp().globalData.user || {}
      const isGuardian =
        user.role === 'student' && user.login_method === 'wechat_guardian'
      const demoPastCourses = Boolean(user.demo_mode)
        ? demoCompletedCourses.map((item) => ({
            ...item,
            statusClass: format.statusClass(item.status),
            subjectClass: subjectClass(item.subject)
          }))
        : []
      const feedbackSource =
        home.latest_feedback ||
        (Boolean(user.demo_mode) && isGuardian
          ? demoGuardianFeedback
          : null)
      const latestFeedback = feedbackSource
        ? {
            ...feedbackSource,
            content_preview:
              String(feedbackSource.content || '').slice(0, 86) +
              (String(feedbackSource.content || '').length > 86 ? '…' : ''),
            course_label: [
              feedbackSource.course && feedbackSource.course.subject,
              feedbackSource.course &&
                feedbackSource.course.target_type_label,
              feedbackSource.course && feedbackSource.course.target_name
            ]
              .filter(Boolean)
              .join(' · ')
          }
        : null
      const previousToday = Number(
        (this.data.home.summary && this.data.home.summary.today_total) || 0
      )
      const nextToday = Number(
        (home.summary && home.summary.today_total) || 0
      )
      this.setData({
        home,
        allCourses,
        courses,
        guardianTeachers,
        teacherFilter: activeTeacherFilter,
        demoPastCourses,
        recentGrades,
        latestFeedback,
        isTeacher: user.role === 'teacher',
        isGuardian,
        isDemo: Boolean(user.demo_mode),
        greeting,
        avatar: format.initials(user.display_name),
        loading: false
      })
      wx.nextTick(() => this.setData({ contentVisible: true }))
      if (!this._hasLoaded || previousToday !== nextToday) {
        countUp.run(this, 'todayDisplay', nextToday, 600)
      }
      this._hasLoaded = true
    } catch (error) {
      this.setData({ loading: false })
      wx.nextTick(() => this.setData({ contentVisible: true }))
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  openCourses() {
    wx.switchTab({ url: '/pages/courses/courses' })
  },

  changeTeacherFilter(event) {
    const key = event.currentTarget.dataset.key || 'all'
    if (key === this.data.teacherFilter) return
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    const allCourses = this.data.allCourses || []
    const courses =
      key === 'all'
        ? allCourses
        : allCourses.filter((c) => c.teacher_key === key)
    this.setData({
      teacherFilter: key,
      courses
    })
  },

  openTeacherApply() {
    wx.navigateTo({ url: '/pages/apply/apply' })
  },

  openGrades() {
    wx.switchTab({ url: '/pages/grades/grades' })
  },

  openCourse(event) {
    const id = event.currentTarget.dataset.id
    const demoFeedbackId = Number(
      event.currentTarget.dataset.demoFeedbackId || 0
    )
    if (
      this.data.isDemo &&
      demoFeedbackId &&
      event.currentTarget.dataset.feedbackStatus === 'published'
    ) {
      wx.navigateTo({
        url:
          '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=' +
          demoFeedbackId
      })
      return
    }
    if (this.data.isTeacher) {
      wx.navigateTo({ url: '/pages/course-edit/course-edit?id=' + id })
      return
    }
    if (
      this.data.isGuardian &&
      event.currentTarget.dataset.feedbackStatus === 'published'
    ) {
      wx.navigateTo({
        url: '/pages/feedback-detail/feedback-detail?courseId=' + id
      })
    }
  },

  openFeedbackEditor(event) {
    wx.navigateTo({
      url:
        '/pages/feedback-edit/feedback-edit?courseId=' +
        event.currentTarget.dataset.id
    })
  },

  openLatestFeedback() {
    if (!this.data.latestFeedback) return
    if (this.data.latestFeedback.demo_feedback) {
      wx.navigateTo({
        url:
          '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=' +
          this.data.latestFeedback.feedback_id
      })
      return
    }
    wx.navigateTo({
      url:
        '/pages/feedback-detail/feedback-detail?courseId=' +
        this.data.latestFeedback.plan_id
    })
  },

  addCourse() {
    wx.navigateTo({ url: '/pages/course-edit/course-edit' })
  },

  quickCreateClass() {
    wx.navigateTo({ url: '/pages/target-edit/target-edit?type=class' })
  },

  quickAddStudents() {
    wx.navigateTo({ url: '/pages/students/students?add=1' })
  },

  openParentInviteGuide() {
    wx.navigateTo({ url: '/pages/accounts/accounts' })
  },

  dismissGuide() {
    const key =
      'zhiflow_guide_dismissed_' + (this.data.isTeacher ? 'teacher' : 'parent')
    try {
      if (wx.setStorageSync) wx.setStorageSync(key, true)
    } catch (e) {
      // ignore
    }
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    this.setData({ guideDismissed: true })
    wx.showToast({
      title: '可在“我的”页面随时重新查看指南',
      icon: 'none'
    })
  },

  openGrade(event) {
    wx.navigateTo({
      url: '/pages/grade-detail/grade-detail?id=' + event.currentTarget.dataset.id
    })
  },

  completeCourse(event) {
    const id = event.currentTarget.dataset.id
    wx.showModal({
      title: '确认已上课',
      content: '确认后将记录本节课时，重复点击不会重复计算。',
      confirmText: '确认完成',
      confirmColor: '#0F6B58',
      success: async (result) => {
        if (!result.confirm) return
        try {
          const data = await api.post('/api/courses/' + id + '/complete')
          if (!data.already_completed && wx.vibrateShort) {
            wx.vibrateShort({ type: 'light' })
          }
          // 乐观更新卡片完成态，让过渡动画先丝滑播放
          const optimisticCourses = (this.data.courses || []).map((c) =>
            String(c.id) === String(id)
              ? {
                  ...c,
                  status: '已上课',
                  statusClass: format.statusClass('已上课'),
                  doneClass: 'course-card--done',
                  can_complete: false
                }
              : c
          )
          this.setData({ courses: optimisticCourses })
          wx.showToast({
            title: data.already_completed ? '这节课已经确认过了' : '已完成',
            icon: 'none'
          })
          this.load({ keepContent: true })
        } catch (error) {
          wx.showToast({ title: error.message || '操作失败', icon: 'none' })
        }
      }
    })
  }
})
