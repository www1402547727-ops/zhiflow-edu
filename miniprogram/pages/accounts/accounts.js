const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

function autoCredentials(studentId) {
  const rand = Math.floor(100 + Math.random() * 900)
  return {
    username: 'stu_' + studentId + '_' + rand,
    password: 'Zf' + studentId + rand + '88'
  }
}

Page({
  behaviors: [pageShare],
  data: {
    items: [],
    availableStudents: [],
    allStudents: [],
    inviteStudentIndex: 0,
    selectedInviteStudentLabel: '请先添加学生档案',
    inviteLoading: false,
    activeInvite: {
      code: '',
      expiresAt: '',
      studentName: ''
    },
    showManualForm: false,
    studentIndex: 0,
    selectedStudentLabel: '',
    username: '',
    password: '',
    creating: false,
    loading: true
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const [data, studentData] = await Promise.all([
        api.get('/api/accounts'),
        api.get('/api/students').catch(() => ({ items: [] }))
      ])
      const available = data.available_students || []
      const rawStudents = (studentData && studentData.items) || available
      const allStudents = rawStudents.map((s) => ({
        ...s,
        pickerLabel:
          s.name +
          (s.grade ? ' · ' + s.grade : '') +
          (s.classes ? ' · ' + s.classes : '')
      }))
      const safeInviteIdx = Math.min(
        this.data.inviteStudentIndex,
        Math.max(0, allStudents.length - 1)
      )
      this.setData({
        items: data.items || [],
        availableStudents: available,
        allStudents,
        inviteStudentIndex: safeInviteIdx,
        selectedInviteStudentLabel: allStudents[safeInviteIdx]
          ? allStudents[safeInviteIdx].pickerLabel
          : '还没有在读学生，请先建班或添加学生',
        studentIndex: 0,
        selectedStudentLabel: this.studentLabel(available, 0),
        loading: false
      })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onInviteStudentChange(event) {
    const index = Number(event.detail.value)
    const student = this.data.allStudents[index]
    this.setData({
      inviteStudentIndex: index,
      selectedInviteStudentLabel: student ? student.pickerLabel : ''
    })
  },

  toggleManualForm() {
    this.setData({ showManualForm: !this.data.showManualForm })
  },

  async ensureStudentAccountAndInvite(studentId, studentName) {
    this.setData({ inviteLoading: true })
    try {
      let data = null
      try {
        data = await api.post(
          '/api/students/' + studentId + '/guardian-invite',
          { auto_create_account: true }
        )
      } catch (err) {
        if (err && err.code === 'student_account_required') {
          const creds = autoCredentials(studentId)
          await api.post('/api/students/account', {
            student_id: studentId,
            username: creds.username,
            password: creds.password
          })
          data = await api.post(
            '/api/students/' + studentId + '/guardian-invite',
            { auto_create_account: true }
          )
        } else {
          throw err
        }
      }
      if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
      this.setData({
        activeInvite: {
          code: (data && data.code) || '',
          expiresAt: (data && data.expires_at) || '',
          studentName: studentName || '学生'
        }
      })
      wx.showToast({ title: '专属绑定码已生成', icon: 'success' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '生成绑定码失败', icon: 'none' })
    } finally {
      this.setData({ inviteLoading: false })
    }
  },

  async quickGenerateInvite() {
    const student = this.data.allStudents[this.data.inviteStudentIndex]
    if (!student) {
      wx.showToast({ title: '请先添加学生档案', icon: 'none' })
      return
    }
    await this.ensureStudentAccountAndInvite(student.id, student.name)
  },

  async generateInviteForAccount(event) {
    const studentId = Number(event.currentTarget.dataset.studentId || 0)
    const studentName = event.currentTarget.dataset.studentName || '学生'
    if (!studentId) return
    await this.ensureStudentAccountAndInvite(studentId, studentName)
    wx.pageScrollTo({ scrollTop: 0, duration: 240 })
  },

  copyInviteMessage() {
    const invite = this.data.activeInvite
    if (!invite || !invite.code) return
    const text =
      '【ZhiFlow 知序 · 家长伴学绑定邀请】\n' +
      '家长您好！' +
      invite.studentName +
      '的课表安排、课后点评反馈及每次考试成绩，均已同步至「ZhiFlow 知序」小程序。\n\n' +
      '👉 绑定只需 2 步：\n' +
      '1. 点击我发给您的小程序卡片（或微信搜索“ZhiFlow 知序”），选择「微信一键登录」；\n' +
      '2. 确认或输入专属学生绑定码：【' +
      invite.code +
      '】，即可完成绑定随时查看！'
    wx.setClipboardData({
      data: text,
      success() {
        wx.showToast({ title: '通知话术已复制，可直接发给家长', icon: 'none' })
      }
    })
  },

  onShareAppMessage(event) {
    const invite = this.data.activeInvite
    if (event && event.from === 'button' && invite && invite.code) {
      return {
        title: '点击绑定「' + invite.studentName + '」的课表与成绩档案',
        path: '/pages/login/login?invite=' + encodeURIComponent(invite.code),
        imageUrl: '/assets/share-cover.png'
      }
    }
    return {
      title: 'ZhiFlow 知序',
      path: '/pages/login/login',
      imageUrl: '/assets/share-cover.png'
    }
  },

  onStudentChange(event) {
    const index = Number(event.detail.value)
    this.setData({
      studentIndex: index,
      selectedStudentLabel: this.studentLabel(this.data.availableStudents, index)
    })
  },

  studentLabel(students, index) {
    const student = students[index]
    if (!student) return '没有尚未开户的在读学生'
    return student.name + ' · ' + (student.grade || '未填年级')
  },

  onInput(event) {
    this.setData({ [event.currentTarget.dataset.field]: event.detail.value })
  },

  async createAccount() {
    const student = this.data.availableStudents[this.data.studentIndex]
    if (!student) {
      wx.showToast({ title: '没有可开户的学生', icon: 'none' })
      return
    }
    if (!String(this.data.username || '').trim()) {
      wx.showToast({ title: '请填写登录账号', icon: 'none' })
      return
    }
    if (String(this.data.password || '').length < 8) {
      wx.showToast({ title: '初始密码至少 8 位', icon: 'none' })
      return
    }
    this.setData({ creating: true })
    try {
      await api.post('/api/students/account', {
        student_id: student.id,
        username: this.data.username,
        password: this.data.password
      })
      wx.showModal({
        title: '账号已创建',
        content:
          '登录账号：' +
          this.data.username +
          '\n初始密码：' +
          this.data.password +
          '\n请让学生首次登录后修改密码。',
        showCancel: false
      })
      this.setData({ username: '', password: '' })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '创建失败', icon: 'none' })
    } finally {
      this.setData({ creating: false })
    }
  },

  resetPassword(event) {
    const item = event.currentTarget.dataset
    wx.showModal({
      title: '重置密码',
      content: '确认重置“' + item.username + '”的密码？旧密码会立即失效。',
      confirmText: '重置',
      confirmColor: '#0f6b58',
      success: async (result) => {
        if (!result.confirm) return
        try {
          const data = await api.post('/api/accounts/' + item.id + '/reset')
          wx.showModal({
            title: '新密码',
            content:
              '账号：' + data.username + '\n新密码：' + data.password,
            showCancel: false
          })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '重置失败', icon: 'none' })
        }
      }
    })
  },

  toggleActive(event) {
    const item = event.currentTarget.dataset
    const active = String(item.active) !== 'true'
    wx.showModal({
      title: active ? '启用账号' : '停用账号',
      content:
        (active ? '启用后账号可以重新登录。' : '停用后已有登录也会立即失效。') +
        '\n账号：' +
        item.username,
      confirmText: active ? '启用' : '停用',
      confirmColor: active ? '#0f6b58' : '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.put('/api/accounts/' + item.id + '/active', { active })
          wx.showToast({ title: active ? '已启用' : '已停用', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '操作失败', icon: 'none' })
        }
      }
    })
  },

  deleteAccount(event) {
    const item = event.currentTarget.dataset
    wx.showModal({
      title: '删除学生账号',
      content:
        '只删除登录账号，学生档案、课程、成绩和课时都会保留。以后可以重新开户。',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.remove('/api/accounts/' + item.id)
          wx.showToast({ title: '账号已删除', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  }
})
