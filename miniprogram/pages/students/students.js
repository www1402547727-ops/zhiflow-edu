const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

function looksLikeSchoolToken(token) {
  const text = String(token || '').trim()
  if (text.length < 2) return false
  return /(学校|中学|小学|一中|二中|三中|四中|五中|六中|七中|八中|九中|十中|附中|附小|实验|外国语|分校)$/.test(
    text
  )
}

function studentDedupKey(name, school, grade) {
  return [
    String(name || '').trim(),
    String(school || '').trim(),
    String(grade || '').trim()
  ].join('||')
}

function parseBatchStudents(rawText, defaultSchool, defaultGrade) {
  const lines = String(rawText || '')
    .replace(/\r/g, '\n')
    .split(/[\n,，;；、]+/)
  const list = []
  const seen = new Set()
  const fallbackSchool = String(defaultSchool || '').trim()
  const fallbackGrade = String(defaultGrade || '').trim()

  lines.forEach((line) => {
    const cleaned = line
      .replace(/^\s*(?:第?\d+\s*[.、:：)）-]|\(\d+\)|（\d+）|[①②③④⑤⑥⑦⑧⑨⑩•·-])\s*/, '')
      .trim()
    if (!cleaned) return

    // 检查是否是 "姓名-学校" 或 "姓名 学校"
    const dashParts = cleaned.split(/\s*[-—｜|]\s*/).filter(Boolean)
    if (dashParts.length === 2 && dashParts[0].length <= 6) {
      const name = dashParts[0].trim()
      const school = dashParts[1].trim() || fallbackSchool
      const key = studentDedupKey(name, school, fallbackGrade)
      if (name && !seen.has(key)) {
        seen.add(key)
        list.push({ name, school, grade: fallbackGrade })
      }
      return
    }

    const tokens = cleaned.split(/\s+/).filter(Boolean)
    if (tokens.length === 2 && looksLikeSchoolToken(tokens[1])) {
      const name = tokens[0].trim()
      const school = tokens[1].trim()
      const key = studentDedupKey(name, school, fallbackGrade)
      if (name && !seen.has(key)) {
        seen.add(key)
        list.push({ name, school, grade: fallbackGrade })
      }
      return
    }

    tokens.forEach((tok) => {
      const name = tok.replace(/^\d+[.、:：)）-]?/, '').trim()
      const key = studentDedupKey(name, fallbackSchool, fallbackGrade)
      if (name && !seen.has(key)) {
        seen.add(key)
        list.push({
          name,
          school: fallbackSchool,
          grade: fallbackGrade
        })
      }
    })
  })
  return list
}

Page({
  behaviors: [pageShare],
  data: {
    status: '全部',
    statuses: ['全部', '在读', '停课'],
    gradeLadder: format.GRADE_LADDER || [
      '一年级',
      '二年级',
      '三年级',
      '四年级',
      '五年级',
      '六年级',
      '初一',
      '初二',
      '初三',
      '高一',
      '高二',
      '高三'
    ],
    schoolChips: [],
    recentSchools: [],
    quickSubjects: ['数学', '物理', '英语', '语文', '化学', '生物'],
    enrollMode: 'none',
    parsedPreview: [],
    justSavedCount: 0,
    search: '',
    items: [],
    visibleItems: [],
    classes: [],
    showAdd: false,
    saving: false,
    form: {
      names: '',
      school: '',
      grade: '初三',
      contact: '',
      class_ids: [],
      one_subject: '数学',
      one_billing_mode: '课时包',
      one_total_hours: 0
    }
  },

  onLoad(options) {
    if (options && options.add) {
      const next = { showAdd: true }
      if (options.mode === 'one' || options.mode === 'class' || options.mode === 'none') {
        next.enrollMode = options.mode
      }
      this.setData(next)
    }
  },

  onShow() {
    if (!this.ensureTeacher()) return
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  ensureTeacher() {
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return false
    }
    if (!app.globalData.user || app.globalData.user.role !== 'teacher') {
      wx.showToast({ title: '只有老师可以管理学生', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return false
    }
    return true
  },

  async load() {
    try {
      const suffix =
        this.data.status === '全部'
          ? ''
          : '?status=' + encodeURIComponent(this.data.status)
      const data = await api.get('/api/students' + suffix)
      const rawItems = data.items || []
      if (Number(data.promoted_count || 0) > 0) {
        wx.showToast({
          title:
            '新学年服务器已自动为 ' +
            Number(data.promoted_count) +
            ' 名学生升年级（初三/高三封顶）',
          icon: 'none'
        })
      }

      const schoolSet = new Set(this.data.recentSchools || [])
      rawItems.forEach((item) => {
        const s = String(item.school || '').trim()
        if (s && s !== '未填学校') schoolSet.add(s)
      })
      const schoolChips = Array.from(schoolSet).slice(0, 10)

      const items = rawItems.map((item) => ({
        ...item,
        gradeDisplay: format.normalizeGradeName
          ? format.normalizeGradeName(item.grade)
          : item.grade,
        initial: String(item.name || '?').slice(0, 1)
      }))

      this.setData({
        items,
        schoolChips,
        showAdd: this.data.showAdd || (!items.length && this.data.status === '全部'),
        classes: (data.classes || []).map((item) => ({
          ...item,
          checked: this.data.form.class_ids.includes(Number(item.id))
        }))
      })
      this.applySearch()
      this.refreshPreview()
    } catch (error) {
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  refreshPreview() {
    const parsedPreview = parseBatchStudents(
      this.data.form.names,
      this.data.form.school,
      this.data.form.grade
    )
    this.setData({ parsedPreview })
  },

  applySearch() {
    const keyword = String(this.data.search || '').trim().toLowerCase()
    const visibleItems = keyword
      ? this.data.items.filter((item) =>
          [item.name, item.school, item.grade, item.classes]
            .join(' ')
            .toLowerCase()
            .includes(keyword)
        )
      : this.data.items
    this.setData({ visibleItems })
  },

  changeStatus(event) {
    this.setData({ status: event.currentTarget.dataset.value })
    this.load()
  },

  onSearch(event) {
    this.setData({ search: event.detail.value })
    this.applySearch()
  },

  toggleAdd() {
    this.setData({ showAdd: !this.data.showAdd })
  },

  pickGrade(event) {
    const value = event.currentTarget.dataset.value
    const nextGrade = this.data.form.grade === value ? '' : value
    this.setData({ 'form.grade': nextGrade }, () => this.refreshPreview())
  },

  pickSchool(event) {
    const value = event.currentTarget.dataset.value
    this.setData({ 'form.school': value }, () => this.refreshPreview())
  },

  pickEnrollMode(event) {
    const mode = event.currentTarget.dataset.mode || 'none'
    this.setData({ enrollMode: mode })
  },

  pickOneSubject(event) {
    const value = event.currentTarget.dataset.value || ''
    this.setData({
      'form.one_subject':
        this.data.form.one_subject === value ? '' : value
    })
  },

  pickOneBillingMode(event) {
    const value = event.currentTarget.dataset.value || '课时包'
    this.setData({ 'form.one_billing_mode': value })
  },

  onFormInput(event) {
    const field = event.currentTarget.dataset.field
    this.setData(
      {
        ['form.' + field]: event.detail.value
      },
      () => {
        if (field === 'names' || field === 'school' || field === 'grade') {
          this.refreshPreview()
        }
      }
    )
  },

  onClassChange(event) {
    const classIds = (event.detail.value || []).map((value) => Number(value))
    this.setData({
      'form.class_ids': classIds,
      classes: this.data.classes.map((item) => ({
        ...item,
        checked: classIds.includes(Number(item.id))
      }))
    })
  },

  async save(event) {
    if (this.data.saving) return
    const keepOpen =
      event &&
      event.currentTarget &&
      String(event.currentTarget.dataset.continue) === '1'
    const parsed = parseBatchStudents(
      this.data.form.names,
      this.data.form.school,
      this.data.form.grade
    )
    if (!parsed.length) {
      wx.showToast({ title: '请填写学生姓名', icon: 'none' })
      return
    }
    const enrollMode = this.data.enrollMode || 'none'
    const enableOneToOne = enrollMode === 'one'
    const classIdsToAssign =
      enrollMode === 'class' ? this.data.form.class_ids || [] : []

    this.setData({ saving: true })
    try {
      // 按 (school, grade) 分组批量提交，确保跨校混贴也能准确写入每个学生的学校
      const groupsMap = new Map()
      const recentSchools = new Set(this.data.recentSchools || [])
      parsed.forEach((stu) => {
        if (stu.school) recentSchools.add(stu.school)
        const key = (stu.school || '') + '||' + (stu.grade || '')
        if (!groupsMap.has(key)) {
          groupsMap.set(key, {
            school: stu.school || '',
            grade: stu.grade || '',
            names: []
          })
        }
        groupsMap.get(key).names.push(stu.name)
      })

      let addedTotal = 0
      let reusedTotal = 0
      const groups = Array.from(groupsMap.values())
      for (let i = 0; i < groups.length; i += 1) {
        const g = groups[i]
        const payload = {
          names: g.names.join('\n'),
          school: g.school,
          grade: g.grade,
          contact: this.data.form.contact,
          class_ids: classIdsToAssign
        }
        if (enableOneToOne) {
          payload.enable_one_to_one = true
          payload.one_to_one = {
            enabled: true,
            subject: String(this.data.form.one_subject || '').trim(),
            billing_mode: this.data.form.one_billing_mode || '课时包',
            total_hours: Number(this.data.form.one_total_hours || 0)
          }
        }
        const data = await api.post('/api/students', payload)
        addedTotal += Number((data && data.added) || 0)
        reusedTotal += Number((data && data.reused) || 0)
      }

      if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
      const modeSuffix =
        enrollMode === 'one'
          ? '（已同步设为一对一）'
          : enrollMode === 'class' && classIdsToAssign.length
            ? '（已加入所选班级）'
            : ''
      wx.showToast({
        title: keepOpen
          ? '已存 ' + parsed.length + ' 人' + modeSuffix + '，请继续录入'
          : '新增 ' + addedTotal + ' 人，更新 ' + reusedTotal + ' 人' + modeSuffix,
        icon: 'none'
      })
      this.setData({
        showAdd: keepOpen,
        justSavedCount: this.data.justSavedCount + parsed.length,
        recentSchools: Array.from(recentSchools),
        parsedPreview: [],
        form: {
          names: '',
          school: '',
          grade: this.data.form.grade || '初三',
          contact: '',
          class_ids: keepOpen ? this.data.form.class_ids : [],
          one_subject: this.data.form.one_subject || '数学',
          one_billing_mode: this.data.form.one_billing_mode || '课时包',
          one_total_hours: 0
        },
        classes: keepOpen
          ? this.data.classes
          : this.data.classes.map((item) => ({ ...item, checked: false }))
      })
      this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  },

  goCreateClass() {
    wx.navigateTo({
      url: '/pages/target-edit/target-edit?type=class'
    })
  },

  openStudent(event) {
    wx.navigateTo({
      url: '/pages/student-detail/student-detail?id=' + event.currentTarget.dataset.id
    })
  },

  openEdit(event) {
    wx.navigateTo({
      url: '/pages/student-edit/student-edit?id=' + event.currentTarget.dataset.id
    })
  }
})
