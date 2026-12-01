const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const { getDemoGuardianFeedback } = require('../../utils/demo-feedback')

const genericShare = {
  title: 'ZhiFlow 知序',
  path: '/pages/login/login?from=share',
  imageUrl: '/assets/share-cover.png'
}

Page({
  behaviors: [pageShare],
  data: {
    courseId: 0,
    course: null,
    feedback: null,
    isTeacher: false,
    demoFeedback: false,
    loading: true,
    error: ''
  },

  onLoad(options) {
    const app = getApp()
    const user = app.globalData.user || {}
    const isTeacher = user.role === 'teacher'
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    const demoFeedback =
      options.demo === '1' &&
      Boolean(user.demo_mode) &&
      (isGuardian || isTeacher)
    if (demoFeedback) {
      const sample = getDemoGuardianFeedback(options.feedbackId)
      this.setData({
        demoFeedback: true,
        course: sample.course,
        feedback: sample,
        isTeacher: false,
        loading: false
      })
      return
    }
    const courseId = Number(options.courseId || 0)
    if (!Number.isInteger(courseId) || courseId <= 0) {
      this.setData({ loading: false, error: '课程编号无效' })
      return
    }
    if (!app.globalData.token) {
      const redirect =
        '/pages/feedback-detail/feedback-detail?courseId=' +
        encodeURIComponent(courseId)
      wx.reLaunch({
        url: '/pages/login/login?redirect=' + encodeURIComponent(redirect)
      })
      return
    }
    if (!isTeacher && !isGuardian) {
      wx.showToast({ title: '请使用微信家长身份查看', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.setData({ courseId, isTeacher })
    this.load()
  },

  async load() {
    if (this.data.demoFeedback) return
    if (!this.data.courseId) {
      this.setData({ loading: false, error: '课程编号无效' })
      return
    }
    this.setData({ loading: true, error: '' })
    try {
      const data = await api.get(
        '/api/courses/' + this.data.courseId + '/feedback'
      )
      this.setData({
        course: data.course,
        feedback: data.feedback,
        loading: false
      })
    } catch (error) {
      this.setData({
        loading: false,
        error: error.message || '课堂反馈加载失败'
      })
    }
  },

  onShareAppMessage(event) {
    if (!event || event.from !== 'button') {
      return genericShare
    }
    if (
      (!this.data.isTeacher ||
        !this.data.feedback ||
        this.data.feedback.status !== 'published')
    ) {
      return {
        title: 'ZhiFlow 知序',
        path: '/pages/login/login',
        imageUrl: '/assets/share-cover.png'
      }
    }
    return {
      title:
        '课堂反馈 · ' +
        ((this.data.course && this.data.course.subject) || '本节课'),
      path:
        '/pages/feedback-detail/feedback-detail?courseId=' +
        encodeURIComponent(this.data.courseId),
      imageUrl: '/assets/share-cover.png'
    }
  }
})
