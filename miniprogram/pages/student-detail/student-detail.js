const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

const genericShare = {
  title: 'ZhiFlow 知序',
  path: '/pages/login/login?from=share',
  imageUrl: '/assets/share-cover.png'
}

function moneyText(value) {
  const amount = Number(value || 0)
  return amount.toFixed(2).replace(/\.00$/, '').replace(/(\.\d)0$/, '$1')
}

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    student: {},
    lessons: [],
    grades: [],
    weak_knowledge: [],
    reasons: [],
    guardian: {},
    lessonCharge: {
      summary: {
        unpaid_count: 0,
        unpaid_amount: 0,
        paid_count: 0,
        paid_amount: 0,
        waived_count: 0
      },
      one_to_one_students: [],
      items: []
    },
    inviteCode: '',
    inviteExpires: '',
    inviteLoading: false,
    isTeacher: false,
    classHoursSummary: {
      total_lessons: 0,
      attended_lessons: 0,
      leave_lessons: 0,
      by_class: []
    },
    loading: true
  },

  onLoad(options) {
    const user = (getApp().globalData || {}).user || {}
    this.setData({
      id: Number(options.id),
      isTeacher: user.role === 'teacher'
    })
    this.load()
  },

  onShow() {
    if (this.data.id && !this.data.loading) this.load()
  },

  async load() {
    try {
      const data = await api.get('/api/students/' + this.data.id)
      const grades = (data.grades || []).map((item) => ({
        ...item,
        score_text:
          item.score === null || item.score === undefined
            ? item.status || '未录入'
            : Number(item.score) + '/' + Number(item.full_score || 0)
      }))
      const student = data.student || {}
      const lessonCharge = data.lesson_charge || {}
      const chargeItems = (lessonCharge.items || []).map((item) => ({
        ...item,
        amount_text: moneyText(item.amount),
        status_class:
          item.status === '已收'
            ? 'charge-status--paid'
            : item.status === '免收'
              ? 'charge-status--waived'
              : 'charge-status--unpaid'
      }))
      const oneToOneRows = (
        lessonCharge.one_to_one_students || []
      )
        .filter((item) => item.billing_mode === '按次')
        .map((item) => ({
          ...item,
          default_fee_text: moneyText(item.default_lesson_fee),
          unpaid_amount_text: moneyText(item.unpaid_amount)
        }))
      this.setData({
        student: {
          ...student,
          initial: String(student.name || '?').slice(0, 1),
          classesText:
            student.classes && student.classes.length
              ? student.classes.join('、')
              : '当前没有班级'
        },
        lessons: data.lessons || [],
        classHoursSummary: data.class_hours_summary || {
          total_lessons: 0,
          attended_lessons: 0,
          leave_lessons: 0,
          by_class: []
        },
        grades,
        weak_knowledge: data.weak_knowledge || [],
        reasons: data.reasons || [],
        guardian: data.guardian || {},
        lessonCharge: {
          summary: {
            ...(lessonCharge.summary || {})
          },
          summary_unpaid_amount_text: moneyText(
            lessonCharge.summary && lessonCharge.summary.unpaid_amount
          ),
          summary_paid_amount_text: moneyText(
            lessonCharge.summary && lessonCharge.summary.paid_amount
          ),
          one_to_one_students: oneToOneRows,
          items: chargeItems
        },
        loading: false
      })
      wx.setNavigationBarTitle({ title: (data.student && data.student.name) || '学生详情' })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  openEdit() {
    wx.navigateTo({ url: '/pages/student-edit/student-edit?id=' + this.data.id })
  },

  openGrade(event) {
    wx.navigateTo({
      url: '/pages/grade-detail/grade-detail?id=' + event.currentTarget.dataset.id
    })
  },

  openAccounts() {
    wx.navigateTo({ url: '/pages/accounts/accounts' })
  },

  openSemesterReport() {
    wx.navigateTo({
      url: '/pages/semester-report/semester-report?studentId=' + this.data.id
    })
  },

  onLessonFeeInput(event) {
    const index = Number(event.currentTarget.dataset.index)
    this.setData({
      ['lessonCharge.one_to_one_students[' + index + '].default_fee_text']:
        event.detail.value
    })
  },

  async saveLessonFee(event) {
    const index = Number(event.currentTarget.dataset.index)
    const row = this.data.lessonCharge.one_to_one_students[index]
    const amount = Number(row && row.default_fee_text)
    if (!Number.isFinite(amount) || amount < 0) {
      wx.showToast({ title: '请输入正确的单节价格', icon: 'none' })
      return
    }
    try {
      await api.put('/api/one-to-one/' + row.id + '/lesson-fee', {
        default_lesson_fee: amount
      })
      wx.showToast({ title: '单节价格已保存', icon: 'success' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    }
  },

  markChargePaid(event) {
    const item = this.data.lessonCharge.items.find(
      (charge) => Number(charge.id) === Number(event.currentTarget.dataset.id)
    )
    if (!item) return
    const current = Number(item.amount || 0)
    wx.showModal({
      title: '确认收款',
      content: current
        ? '当前记录 ¥' + moneyText(current) + '。留空按此金额确认。'
        : '请输入本次实收金额。',
      editable: true,
      placeholderText: '实收金额（元）',
      confirmText: '确认已收',
      confirmColor: '#177A4B',
      success: async (result) => {
        if (!result.confirm) return
        const entered = String(result.content || '').trim()
        const amount = entered ? Number(entered) : current
        if (!Number.isFinite(amount) || amount <= 0) {
          wx.showToast({ title: '实收金额必须大于 0', icon: 'none' })
          return
        }
        await this.updateCharge(item.id, { status: '已收', amount })
      }
    })
  },

  waiveCharge(event) {
    const id = Number(event.currentTarget.dataset.id)
    wx.showModal({
      title: '标记免收',
      content: '免收后这笔课次费用将不再计入待收金额，可以之后撤回修改。',
      confirmText: '确认免收',
      confirmColor: '#177A4B',
      success: async (result) => {
        if (!result.confirm) return
        await this.updateCharge(id, { status: '免收' })
      }
    })
  },

  resetCharge(event) {
    this.updateCharge(Number(event.currentTarget.dataset.id), {
      status: '未收'
    })
  },

  async updateCharge(id, payload) {
    try {
      await api.put('/api/lesson-charges/' + id, payload)
      wx.showToast({ title: '收款记录已更新', icon: 'success' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '更新失败', icon: 'none' })
    }
  },

  async createGuardianInvite() {
    if (this.data.inviteLoading) return
    this.setData({ inviteLoading: true })
    try {
      let data = null
      try {
        data = await api.post(
          '/api/students/' + this.data.id + '/guardian-invite',
          { auto_create_account: true }
        )
      } catch (err) {
        if (err && err.code === 'student_account_required') {
          const rand = Math.floor(100 + Math.random() * 900)
          await api.post('/api/students/account', {
            student_id: this.data.id,
            username: 'stu_' + this.data.id + '_' + rand,
            password: 'Zf' + this.data.id + rand + '88'
          })
          data = await api.post(
            '/api/students/' + this.data.id + '/guardian-invite',
            { auto_create_account: true }
          )
        } else {
          throw err
        }
      }
      this.setData({
        inviteCode: data.code || '',
        inviteExpires: data.expires_at || ''
      })
      wx.showToast({ title: '绑定码已生成', icon: 'success' })
    } catch (error) {
      wx.showToast({ title: error.message || '生成失败', icon: 'none' })
    } finally {
      this.setData({ inviteLoading: false })
    }
  },

  copyGuardianCode() {
    if (!this.data.inviteCode) return
    const studentName = (this.data.student && this.data.student.name) || '孩子'
    const text =
      '【ZhiFlow 知序 · 家长伴学绑定邀请】\n' +
      '家长您好！' +
      studentName +
      '的课表安排、课后点评反馈及每次考试成绩，均已同步至「ZhiFlow 知序」小程序。\n\n' +
      '👉 绑定只需 2 步：\n' +
      '1. 点击我发给您的小程序卡片（或微信搜索“ZhiFlow 知序”），选择「微信一键登录」；\n' +
      '2. 确认或输入专属学生绑定码：【' +
      this.data.inviteCode +
      '】，即可完成绑定随时查看！'
    wx.setClipboardData({
      data: text,
      success() {
        wx.showToast({ title: '通知话术已复制', icon: 'success' })
      }
    })
  },

  onShareAppMessage(event) {
    if (!event || event.from !== 'button') {
      return genericShare
    }
    if (!this.data.inviteCode) {
      return {
        title: 'ZhiFlow 知序',
        path: '/pages/login/login',
        imageUrl: '/assets/share-cover.png'
      }
    }
    return {
      title: '邀请您绑定学生：' + (this.data.student.name || ''),
      path:
        '/pages/login/login?invite=' +
        encodeURIComponent(this.data.inviteCode),
      imageUrl: '/assets/share-cover.png'
    }
  }
})
