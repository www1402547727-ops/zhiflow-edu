const api = require('../../utils/api')

function stageClass(tag) {
  if (tag === '重度使用') return 'tag-heavy'
  if (tag === '活跃中') return 'tag-active'
  if (tag === '未录学生' || tag === '未排消课') return 'tag-warn'
  if (tag === '管理员') return 'tag-admin'
  return 'tag-muted'
}

function sortTeachers(items, mode) {
  const list = [...(items || [])]
  if (mode === 'created') {
    return list
  }
  return list.sort((a, b) => {
    if (Boolean(a.is_admin) !== Boolean(b.is_admin)) {
      return a.is_admin ? 1 : -1
    }
    const sa = a.stats || {}
    const sb = b.stats || {}
    if ((sb.week_lessons || 0) !== (sa.week_lessons || 0)) {
      return (sb.week_lessons || 0) - (sa.week_lessons || 0)
    }
    if ((sb.month_lessons || 0) !== (sa.month_lessons || 0)) {
      return (sb.month_lessons || 0) - (sa.month_lessons || 0)
    }
    if ((sb.student_count || 0) !== (sa.student_count || 0)) {
      return (sb.student_count || 0) - (sa.student_count || 0)
    }
    return String(b. stats && b.stats.last_active_at || '').localeCompare(
      String(a.stats && a.stats.last_active_at || '')
    )
  })
}

Page({
  data: {
    user: {},
    loading: true,
    submitting: false,
    showCreateForm: false,
    sortMode: 'activity',
    rawItems: [],
    items: [],
    summary: {
      total_teachers: 0,
      active_7d_teachers: 0,
      heavy_teachers: 0,
      total_students: 0,
      total_bound_guardians: 0,
      today_lessons: 0,
      week_lessons: 0,
      month_lessons: 0,
      total_feedbacks: 0,
      total_exams: 0
    },
    otherAccounts: [],
    form: {
      display_name: '',
      username: '',
      password: '',
      personal: false,
      note: ''
    }
  },

  onShow() {
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = app.globalData.user || {}
    if (!user.is_platform_admin) {
      wx.switchTab({ url: '/pages/home/home' })
      return
    }
    const currentKey = String(user.username || '').trim().toLowerCase()
    const otherAccounts =
      typeof app.getSavedAccounts === 'function'
        ? app.getSavedAccounts().filter((item) => item.key !== currentKey)
        : []
    this.setData({ user, otherAccounts })
    this.loadTeachers()
  },

  onPullDownRefresh() {
    this.loadTeachers().finally(() => wx.stopPullDownRefresh())
  },

  toggleCreateForm() {
    this.setData({ showCreateForm: !this.data.showCreateForm })
  },

  changeSort(e) {
    const mode = e.currentTarget.dataset.mode || 'activity'
    this.setData({
      sortMode: mode,
      items: sortTeachers(this.data.rawItems, mode)
    })
  },

  async loadTeachers() {
    this.setData({ loading: true })
    try {
      const data = await api.get('/api/admin/teachers')
      const rawItems = ((data && data.items) || []).map((item) => {
        const stats = item.stats || {}
        return {
          ...item,
          stageClass: stageClass(stats.stage_tag)
        }
      })
      this.setData({
        rawItems,
        items: sortTeachers(rawItems, this.data.sortMode),
        summary: (data && data.summary) || this.data.summary,
        loading: false
      })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({
        title: (error && error.message) || '加载失败',
        icon: 'none'
      })
    }
  },

  onInput(e) {
    const field = e.currentTarget.dataset.field
    this.setData({
      ['form.' + field]: e.detail.value
    })
  },

  chooseType(e) {
    const personal = String(e.currentTarget.dataset.personal) === 'true'
    this.setData({ 'form.personal': personal })
  },

  async submitCreate() {
    if (this.data.submitting) return
    const { display_name, username, password, personal, note } = this.data.form
    if (!String(display_name || '').trim()) {
      wx.showToast({ title: '请填写老师称呼', icon: 'none' })
      return
    }
    if (!String(username || '').trim()) {
      wx.showToast({ title: '请填写登录账号', icon: 'none' })
      return
    }
    if (String(password || '').trim().length < 6) {
      wx.showToast({ title: '初始密码至少 6 位', icon: 'none' })
      return
    }
    this.setData({ submitting: true })
    try {
      await api.post('/api/admin/teachers', {
        display_name: String(display_name).trim(),
        username: String(username).trim(),
        password: String(password).trim(),
        personal: Boolean(personal),
        note: String(note || '').trim()
      })
      wx.showToast({ title: '已开通', icon: 'success' })
      this.setData({
        showCreateForm: false,
        form: {
          display_name: '',
          username: '',
          password: '',
          personal: false,
          note: ''
        }
      })
      await this.loadTeachers()
    } catch (error) {
      wx.showToast({
        title: (error && error.message) || '开通失败',
        icon: 'none',
        duration: 2600
      })
    } finally {
      this.setData({ submitting: false })
    }
  },

  async toggleTeacher(e) {
    const { slug, active, name } = e.currentTarget.dataset
    const nextActive = !active
    const actionLabel = nextActive ? '启用' : '停用'
    const res = await new Promise((resolve) => {
      wx.showModal({
        title: actionLabel + '账号',
        content: '确定要' + actionLabel + '「' + name + '」吗？',
        confirmColor: nextActive ? '#0f6b58' : '#b42318',
        success: resolve,
        fail: () => resolve({ confirm: false })
      })
    })
    if (!res.confirm) return
    try {
      await api.post('/api/admin/teachers/' + encodeURIComponent(slug) + '/toggle', {
        active: nextActive
      })
      wx.showToast({ title: '已' + actionLabel, icon: 'success' })
      await this.loadTeachers()
    } catch (error) {
      wx.showToast({
        title: (error && error.message) || '操作失败',
        icon: 'none'
      })
    }
  },

  switchAccount(e) {
    const key = e.currentTarget.dataset.key
    const app = getApp()
    if (typeof app.switchSavedAccount === 'function') {
      app.switchSavedAccount(key)
    }
  },

  logout() {
    const app = getApp()
    app.setSession('', null)
    wx.reLaunch({ url: '/pages/login/login' })
  }
})
