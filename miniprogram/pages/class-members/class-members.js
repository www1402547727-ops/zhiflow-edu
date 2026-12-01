const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

function looksLikeSchoolToken(token) {
  const text = String(token || '').trim()
  if (text.length < 2) return false
  return /(学校|中学|小学|一中|二中|三中|四中|五中|六中|七中|八中|九中|十中|附中|附小|实验|外国语|分校)$/.test(
    text
  )
}

function parseQuickClassStudents(rawText, defaultSchool) {
  const lines = String(rawText || '')
    .replace(/\r/g, '\n')
    .split(/[\n,，;；、]+/)
  const result = []
  const seen = new Set()
  const fallbackSchool = String(defaultSchool || '').trim()

  lines.forEach((segment) => {
    const cleaned = segment
      .replace(/^\s*(?:第?\d+\s*[.、:：)）-]|\(\d+\)|（\d+）|[①②③④⑤⑥⑦⑧⑨⑩•·-])\s*/, '')
      .trim()
    if (!cleaned) return
    const dashParts = cleaned.split(/\s*[-—｜|]\s*/).filter(Boolean)
    if (dashParts.length === 2 && dashParts[0].length <= 6) {
      const name = dashParts[0].trim()
      const school = dashParts[1].trim() || fallbackSchool
      const key = name + '||' + school
      if (name && !seen.has(key)) {
        seen.add(key)
        result.push({ name, school })
      }
      return
    }
    const parts = cleaned.split(/\s+/).filter(Boolean)
    if (parts.length === 2 && looksLikeSchoolToken(parts[1])) {
      const name = parts[0].trim()
      const school = parts[1].trim()
      const key = name + '||' + school
      if (name && !seen.has(key)) {
        seen.add(key)
        result.push({ name, school })
      }
      return
    }
    parts.forEach((tok) => {
      const name = tok.replace(/^\d+[.、:：)）-]?/, '').trim()
      const key = name + '||' + fallbackSchool
      if (name && !seen.has(key)) {
        seen.add(key)
        result.push({ name, school: fallbackSchool })
      }
    })
  })
  return result
}

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    className: '',
    classGrade: '',
    students: [],
    selectedIds: [],
    schoolChips: [],
    newStudentSchool: '',
    newStudentNames: '',
    addingStudents: false,
    loading: true,
    saving: false
  },

  onLoad(options) {
    this.setData({ id: Number(options.id) })
    this.load()
  },

  onShow() {
    if (this._loadedOnce && this.data.id) {
      this.load()
    }
    this._loadedOnce = true
  },

  goAddStudents() {
    wx.navigateTo({ url: '/pages/students/students?add=1&mode=class' })
  },

  async load() {
    try {
      const [targets, studentData] = await Promise.all([
        api.get('/api/targets'),
        api.get('/api/students')
      ])
      const target = (targets.classes || []).find(
        (item) => Number(item.id) === this.data.id
      )
      if (!target) throw new Error('班级不存在')
      const selectedIds = (target.members || []).map((item) => Number(item.id))
      const rawStudents = studentData.items || []
      const schoolSet = new Set()
      rawStudents.forEach((stu) => {
        const s = String(stu.school || '').trim()
        if (s && s !== '未填学校') schoolSet.add(s)
      })
      const schoolChips = Array.from(schoolSet).slice(0, 10)
      let defaultSchool = this.data.newStudentSchool
      if (!defaultSchool && schoolChips.length === 1) {
        defaultSchool = schoolChips[0]
      }
      this.setData({
        className: target.name,
        classGrade: target.grade || '',
        selectedIds,
        schoolChips,
        newStudentSchool: defaultSchool,
        students: rawStudents.map((item) => ({
          ...item,
          checked: selectedIds.includes(Number(item.id))
        })),
        loading: false
      })
      wx.setNavigationBarTitle({ title: target.name + '名单' })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onNewNamesInput(event) {
    this.setData({ newStudentNames: event.detail.value || '' })
  },

  onNewSchoolInput(event) {
    this.setData({ newStudentSchool: event.detail.value || '' })
  },

  pickSchoolChip(event) {
    const school = event.currentTarget.dataset.school || ''
    this.setData({
      newStudentSchool:
        this.data.newStudentSchool === school ? '' : school
    })
  },

  async addNewStudentsToClass() {
    if (this.data.addingStudents) return
    const raw = String(this.data.newStudentNames || '').trim()
    if (!raw) {
      wx.showToast({ title: '请先输入学生姓名', icon: 'none' })
      return
    }
    const parsed = parseQuickClassStudents(
      raw,
      this.data.newStudentSchool
    )
    if (!parsed.length) {
      wx.showToast({ title: '请先输入有效的学生姓名', icon: 'none' })
      return
    }
    this.setData({ addingStudents: true })
    try {
      const bySchool = new Map()
      parsed.forEach((stu) => {
        const sKey = stu.school || ''
        if (!bySchool.has(sKey)) bySchool.set(sKey, [])
        bySchool.get(sKey).push(stu.name)
      })
      const entries = Array.from(bySchool.entries())
      for (let i = 0; i < entries.length; i += 1) {
        const [schoolVal, namesList] = entries[i]
        await api.post('/api/students', {
          names: namesList.join('\n'),
          school: schoolVal,
          grade: this.data.classGrade || '',
          contact: '',
          class_ids: [this.data.id]
        })
      }
      this.setData({ newStudentNames: '' })
      wx.showToast({ title: '已加入本班', icon: 'success' })
      await this.load()
    } catch (error) {
      wx.showToast({ title: error.message || '添加失败', icon: 'none' })
    } finally {
      this.setData({ addingStudents: false })
    }
  },

  selectAll() {
    const selectedIds = this.data.students.map((item) => Number(item.id))
    this.setData({
      selectedIds,
      students: this.data.students.map((item) => ({ ...item, checked: true }))
    })
  },

  clearAll() {
    this.setData({
      selectedIds: [],
      students: this.data.students.map((item) => ({ ...item, checked: false }))
    })
  },

  onSelectionChange(event) {
    const selectedIds = (event.detail.value || []).map((value) => Number(value))
    this.setData({
      selectedIds,
      students: this.data.students.map((item) => ({
        ...item,
        checked: selectedIds.includes(Number(item.id))
      }))
    })
  },

  async save() {
    this.setData({ saving: true })
    try {
      await api.put('/api/classes/' + this.data.id + '/members', {
        student_ids: this.data.selectedIds
      })
      wx.showToast({ title: '名单已保存', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 450)
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
