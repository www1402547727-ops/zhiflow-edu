const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    isNew: true,
    options: {
      classes: [],
      one_to_one_students: [],
      locations: [],
      subjects: []
    },
    targetOptions: [],
    targetIndex: 0,
    selectedTargetLabel: '',
    form: {
      target_type: '班级',
      target_id: null,
      plan_date: format.localDate(),
      start: '19:00',
      end: '20:30',
      subject: '',
      location: '',
      location_id: null,
      note: '',
      status: '待上课'
    },
    statusClass: 'status-pending',
    attendanceMembers: [],
    savingAttendance: false,
    saving: false,
    error: ''
  },

  onLoad(options) {
    const app = getApp()
    if (!app.globalData.token || !app.globalData.user || app.globalData.user.role !== 'teacher') {
      wx.showToast({ title: '只有老师可以编辑课程', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    const id = options.id ? Number(options.id) : null
    const planDate = options.date ? decodeURIComponent(options.date) : format.localDate()
    this.setData({
      id,
      isNew: !id,
      'form.plan_date': planDate
    })
    wx.setNavigationBarTitle({ title: id ? '编辑课程' : '新增课程' })
    this.load()
  },

  onShow() {
    if (this._loadedOnce) {
      this.reloadOptionsOnly()
    }
    this._loadedOnce = true
  },

  async reloadOptionsOnly() {
    try {
      const prevCount = (this.data.targetOptions || []).length
      const options = await api.get('/api/options')
      this.setData({ options })
      const type = this.data.form.target_type
      const nextList =
        type === '班级'
          ? options.classes || []
          : options.one_to_one_students || []
      if (nextList.length > prevCount && nextList.length > 0) {
        const newest = nextList[nextList.length - 1]
        this.setData({
          'form.target_id': newest.id,
          'form.subject': newest.subject || this.data.form.subject
        })
      }
      this.refreshTargets()
    } catch (e) {
      // 忽略静默刷新失败
    }
  },

  createNewTarget() {
    const type = this.data.form.target_type === '班级' ? 'class' : 'one'
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=' + type
    })
  },

  async load() {
    try {
      const [options, courseData] = await Promise.all([
        api.get('/api/options'),
        this.data.id ? api.get('/api/courses/' + this.data.id) : Promise.resolve(null)
      ])
      this.setData({ options })
      if (courseData) {
        const course = courseData.course
        this.setData({
          form: {
            target_type: course.target_type,
            target_id: course.target_id || course.class_id || course.student_id,
            plan_date: course.plan_date,
            start: course.start,
            end: course.end,
            subject: course.subject || '',
            location: course.location || '',
            location_id: course.location_id || null,
            note: course.note || '',
            status: course.status || '待上课'
          },
          attendanceMembers: course.attendance_members || [],
          statusClass: format.statusClass(course.status)
        })
      }
      this.refreshTargets()
    } catch (error) {
      this.setData({ error: error.message || '加载失败' })
    }
  },

  refreshTargets() {
    const type = this.data.form.target_type
    const targetOptions =
      type === '班级' ? this.data.options.classes || [] : this.data.options.one_to_one_students || []
    let targetIndex = targetOptions.findIndex(
      (item) => Number(item.id) === Number(this.data.form.target_id)
    )
    if (targetIndex < 0) targetIndex = 0
    const selected = targetOptions[targetIndex]
    this.setData({
      targetOptions,
      targetIndex,
      selectedTargetLabel: selected ? selected.label : '',
      'form.target_id': selected ? selected.id : null
    })
    if (selected && !this.data.form.subject) {
      this.setData({ 'form.subject': selected.subject || '' })
    }
  },

  chooseType(event) {
    const type = event.currentTarget.dataset.type
    if (type === this.data.form.target_type) return
    this.setData({
      'form.target_type': type,
      'form.target_id': null,
      'form.subject': '',
      selectedTargetLabel: ''
    })
    this.refreshTargets()
  },

  chooseTarget(event) {
    const index = Number(event.detail.value)
    const target = this.data.targetOptions[index]
    this.setData({
      targetIndex: index,
      selectedTargetLabel: target ? target.label : '',
      'form.target_id': target ? target.id : null,
      'form.subject': target && target.subject ? target.subject : this.data.form.subject
    })
  },

  quickSubject(event) {
    this.setData({ 'form.subject': event.currentTarget.dataset.subject })
  },

  chooseDate(event) {
    this.setData({ 'form.plan_date': event.detail.value })
  },

  chooseStart(event) {
    this.setData({ 'form.start': event.detail.value })
  },

  chooseEnd(event) {
    this.setData({ 'form.end': event.detail.value })
  },

  chooseStatus(event) {
    const status = event.currentTarget.dataset.value
    this.setData({
      'form.status': status,
      statusClass: format.statusClass(status)
    })
  },

  async toggleMemberLeave(event) {
    if (!this.data.id || this.data.savingAttendance) return
    const sid = Number(event.currentTarget.dataset.id)
    const nextMembers = (this.data.attendanceMembers || []).map((item) => {
      if (Number(item.student_id) !== sid) return item
      return {
        ...item,
        status: item.status === '请假' ? '出勤' : '请假'
      }
    })
    const leaveIds = nextMembers
      .filter((item) => item.status === '请假')
      .map((item) => Number(item.student_id))
    this.setData({ attendanceMembers: nextMembers, savingAttendance: true })
    try {
      const res = await api.put('/api/courses/' + this.data.id + '/attendance', {
        leave_student_ids: leaveIds
      })
      if (res && res.course && res.course.attendance_members) {
        this.setData({ attendanceMembers: res.course.attendance_members })
      }
      wx.showToast({ title: '已更新请假名单', icon: 'none' })
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
      this.load()
    } finally {
      this.setData({ savingAttendance: false })
    }
  },

  onInput(event) {
    const field = event.currentTarget.dataset.field
    this.setData({ ['form.' + field]: event.detail.value, error: '' })
  },

  onLocationInput(event) {
    this.setData({
      'form.location': event.detail.value,
      'form.location_id': null,
      error: ''
    })
  },

  quickLocation(event) {
    this.setData({
      'form.location': event.currentTarget.dataset.name,
      'form.location_id': Number(event.currentTarget.dataset.id)
    })
  },

  payload() {
    return {
      target_type: this.data.form.target_type,
      target_id: this.data.form.target_id,
      plan_date: this.data.form.plan_date,
      start: this.data.form.start,
      end: this.data.form.end,
      subject: this.data.form.subject,
      location: this.data.form.location,
      location_id: this.data.form.location_id,
      note: this.data.form.note,
      status: this.data.form.status
    }
  },

  async save() {
    if (this.data.saving) return
    if (!this.data.form.target_id) {
      this.setData({ error: '请选择班级或一对一学生' })
      return
    }
    this.setData({ saving: true, error: '' })
    try {
      if (this.data.isNew) {
        await api.post('/api/courses', this.payload())
      } else {
        await api.put('/api/courses/' + this.data.id, this.payload())
      }
      wx.showToast({ title: '已保存', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 500)
    } catch (error) {
      this.setData({ error: error.message || '保存失败' })
    } finally {
      this.setData({ saving: false })
    }
  },

  completeCourse() {
    wx.showModal({
      title: '确认已上课',
      content:
        '确认后将记录本节课时；按次结算的一对一会同时生成一笔待收款。重复确认不会重复计算。',
      confirmText: '确认完成',
      confirmColor: '#176b45',
      success: async (result) => {
        if (!result.confirm) return
        try {
          const data = await api.post('/api/courses/' + this.data.id + '/complete')
          wx.showToast({
            title: data.already_completed ? '已经确认过了' : '已完成',
            icon: 'none'
          })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '操作失败', icon: 'none' })
        }
      }
    })
  },

  deleteCourse() {
    wx.showModal({
      title: '删除课程',
      content: '删除后无法恢复。如果课程已经确认上课，对应课时记录也会一并删除。',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        try {
          await api.remove('/api/courses/' + this.data.id)
          wx.showToast({ title: '已删除', icon: 'success' })
          setTimeout(() => wx.navigateBack(), 500)
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  }
})
