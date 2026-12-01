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

function studentDedupKey(name, school) {
  return [String(name || '').trim(), String(school || '').trim()].join('||')
}

function parseStudentNames(rawText, defaultSchool) {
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
      const key = studentDedupKey(name, school)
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
      const key = studentDedupKey(name, school)
      if (name && !seen.has(key)) {
        seen.add(key)
        result.push({ name, school })
      }
      return
    }
    parts.forEach((name) => {
      const normalized = name
        .replace(/^\s*(?:\d+[.、:：)）-]?)\s*/, '')
        .trim()
      const key = studentDedupKey(normalized, fallbackSchool)
      if (normalized && !seen.has(key)) {
        seen.add(key)
        result.push({ name: normalized, school: fallbackSchool })
      }
    })
  })
  return result
}

Page({
  behaviors: [pageShare],
  data: {
    type: 'class',
    id: null,
    isNew: true,
    loading: false,
    saving: false,
    quickGrades: format.GRADE_LADDER || [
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
    quickSubjects: ['数学', '物理', '英语', '语文', '化学', '生物'],
    schoolChips: [],
    existingStudents: [],
    filteredOneStudents: [],
    oneStudentSearch: '',
    selectedOneStudentId: null,
    selectedStudentIds: [],
    showQuickPaste: false,
    studentNamesRaw: '',
    parsedStudents: [],
    studentSchool: '',
    form: {
      name: '',
      school: '',
      grade: '',
      subject: '',
      total_hours: 0,
      billing_mode: '课时包',
      status: '在读',
      contact: '',
      note: '',
      active: true
    }
  },

  onLoad(options) {
    const type = options.type || 'class'
    const id = options.id ? Number(options.id) : null
    const titles = {
      class: id ? '编辑班级' : '新建班级',
      one: id ? '编辑一对一学生' : '新增一对一',
      location: id ? '编辑授课地点' : '新增授课地点'
    }
    this.setData({ type, id, isNew: !id })
    wx.setNavigationBarTitle({ title: titles[type] || '教学对象' })
    this.load()
  },

  onShow() {
    if (
      this._loadedOnce &&
      (this.data.type === 'class' || this.data.type === 'one')
    ) {
      this.refreshExistingStudentsOnly()
    }
    this._loadedOnce = true
  },

  extractSchoolChips(students) {
    const set = new Set()
    ;(students || []).forEach((stu) => {
      const s = String(stu.school || '').trim()
      if (s && s !== '未填学校') set.add(s)
    })
    return Array.from(set).slice(0, 10)
  },

  filterOneStudentList(students, keyword) {
    const kw = String(keyword || '').trim().toLowerCase()
    const list = students || []
    if (!kw) return list
    return list.filter((stu) =>
      [stu.name, stu.school, stu.grade]
        .join(' ')
        .toLowerCase()
        .includes(kw)
    )
  },

  async refreshExistingStudentsOnly() {
    try {
      const studentData = await api.get('/api/students')
      const selectedSet = new Set(
        (this.data.selectedStudentIds || []).map((id) => Number(id))
      )
      const existingStudents = (studentData.items || []).map((stu) => ({
        ...stu,
        checked: selectedSet.has(Number(stu.id))
      }))
      this.setData({
        existingStudents,
        schoolChips: this.extractSchoolChips(existingStudents),
        filteredOneStudents: this.filterOneStudentList(
          existingStudents,
          this.data.oneStudentSearch
        )
      })
    } catch (e) {
      // ignore
    }
  },

  async load() {
    if (!this.data.id && this.data.type === 'location') return
    this.setData({ loading: Boolean(this.data.id) })
    try {
      const requests = [api.get('/api/targets')]
      if (this.data.type === 'class' || this.data.type === 'one') {
        requests.push(api.get('/api/students').catch(() => ({ items: [] })))
      }
      const [data, studentData] = await Promise.all(requests)
      let selectedStudentIds = []
      let selectedOneStudentId = null
      if (this.data.id) {
        let item = null
        if (this.data.type === 'class') {
          item = (data.classes || []).find(
            (row) => Number(row.id) === this.data.id
          )
          if (item && Array.isArray(item.members)) {
            selectedStudentIds = item.members.map((m) => Number(m.id))
          }
        } else if (this.data.type === 'one') {
          item = (data.one_to_one_students || []).find(
            (row) => Number(row.id) === this.data.id
          )
          if (item && item.student_id) {
            selectedOneStudentId = Number(item.student_id)
          }
        } else {
          item = (data.locations || []).find(
            (row) => Number(row.id) === this.data.id
          )
        }
        if (!item) throw new Error('没有找到要编辑的记录')
        let itemSchool = item.school || ''
        if (
          !itemSchool &&
          selectedOneStudentId &&
          studentData &&
          Array.isArray(studentData.items)
        ) {
          const matchedStu = studentData.items.find(
            (s) => Number(s.id) === selectedOneStudentId
          )
          if (matchedStu && matchedStu.school) {
            itemSchool = matchedStu.school
          }
        }
        this.setData({
          selectedOneStudentId,
          form: {
            name: item.name || '',
            school: itemSchool,
            grade: item.grade || '',
            subject: item.subject || '',
            total_hours:
              item.initial_hours === undefined ? 0 : Number(item.initial_hours),
            billing_mode: item.billing_mode || '课时包',
            status: item.status || '在读',
            contact: item.contact || '',
            note: item.note || '',
            active: item.active === undefined ? true : Boolean(Number(item.active))
          }
        })
      }

      if (
        (this.data.type === 'class' || this.data.type === 'one') &&
        studentData
      ) {
        const selectedSet = new Set(selectedStudentIds)
        const existingStudents = (studentData.items || []).map((stu) => ({
          ...stu,
          checked: selectedSet.has(Number(stu.id))
        }))
        this.setData({
          existingStudents,
          schoolChips: this.extractSchoolChips(existingStudents),
          filteredOneStudents: this.filterOneStudentList(
            existingStudents,
            this.data.oneStudentSearch
          ),
          selectedStudentIds,
          showQuickPaste: false
        })
      }
      this.setData({ loading: false })
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onExistingStudentsChange(event) {
    const selectedStudentIds = (event.detail.value || []).map((v) => Number(v))
    const selectedSet = new Set(selectedStudentIds)
    this.setData({
      selectedStudentIds,
      existingStudents: this.data.existingStudents.map((stu) => ({
        ...stu,
        checked: selectedSet.has(Number(stu.id))
      }))
    })
  },

  onOneStudentSearch(event) {
    const oneStudentSearch = event.detail.value || ''
    this.setData({
      oneStudentSearch,
      filteredOneStudents: this.filterOneStudentList(
        this.data.existingStudents,
        oneStudentSearch
      )
    })
  },

  pickOneStudent(event) {
    const studentId = Number(event.currentTarget.dataset.id)
    const stu = (this.data.existingStudents || []).find(
      (item) => Number(item.id) === studentId
    )
    if (!stu) return
    this.setData({
      selectedOneStudentId: studentId,
      'form.name': stu.name || '',
      'form.school': stu.school || '',
      'form.grade': stu.grade || this.data.form.grade || '',
      'form.contact': stu.contact || this.data.form.contact || ''
    })
  },

  goBatchAddStudents() {
    wx.navigateTo({ url: '/pages/students/students?add=1&mode=class' })
  },

  goAddOneStudent() {
    wx.navigateTo({ url: '/pages/students/students?add=1&mode=one' })
  },

  toggleQuickPaste() {
    this.setData({ showQuickPaste: !this.data.showQuickPaste })
  },

  onInput(event) {
    this.setData({
      ['form.' + event.currentTarget.dataset.field]: event.detail.value
    })
  },

  pickQuickField(event) {
    const field = event.currentTarget.dataset.field
    const value = event.currentTarget.dataset.value
    const nextValue = this.data.form[field] === value ? '' : value
    const update = { ['form.' + field]: nextValue }
    if (
      this.data.type === 'class' &&
      this.data.isNew &&
      !String(this.data.form.name || '').trim()
    ) {
      const grade = field === 'grade' ? nextValue : this.data.form.grade
      const subject = field === 'subject' ? nextValue : this.data.form.subject
      if (grade && subject) {
        update['form.name'] = grade + subject + '班'
      }
    }
    this.setData(update)
  },

  onStudentNamesInput(event) {
    const raw = event.detail.value || ''
    this.setData({
      studentNamesRaw: raw,
      parsedStudents: parseStudentNames(raw, this.data.studentSchool)
    })
  },

  onStudentSchoolInput(event) {
    const school = event.detail.value || ''
    this.setData({
      studentSchool: school,
      parsedStudents: parseStudentNames(this.data.studentNamesRaw, school)
    })
  },

  chooseStatus(event) {
    this.setData({ 'form.status': event.currentTarget.dataset.value })
  },

  chooseBillingMode(event) {
    this.setData({
      'form.billing_mode': event.currentTarget.dataset.value
    })
  },

  onActiveChange(event) {
    this.setData({ 'form.active': Boolean(event.detail.value) })
  },

  async save() {
    if (!String(this.data.form.name || '').trim()) {
      wx.showToast({ title: '请填写名称', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    const base =
      this.data.type === 'class'
        ? '/api/classes'
        : this.data.type === 'one'
          ? '/api/one-to-one'
          : '/api/locations'
    const endpoint = this.data.id ? base + '/' + this.data.id : base
    const payload =
      this.data.type === 'class'
        ? {
            name: this.data.form.name,
            grade: this.data.form.grade,
            subject: this.data.form.subject,
            note: this.data.form.note
          }
        : this.data.type === 'one'
          ? {
              student_id: this.data.selectedOneStudentId || undefined,
              name: this.data.form.name,
              school: this.data.form.school,
              grade: this.data.form.grade,
              subject: this.data.form.subject,
              total_hours: Number(this.data.form.total_hours || 0),
              billing_mode: this.data.form.billing_mode,
              status: this.data.form.status,
              contact: this.data.form.contact,
              note: this.data.form.note
            }
          : {
              name: this.data.form.name,
              note: this.data.form.note,
              active: this.data.form.active ? 1 : 0
            }
    try {
      let result = null
      if (this.data.id) {
        result = await api.put(endpoint, payload)
      } else {
        result = await api.post(endpoint, payload)
      }
      if (this.data.type === 'class') {
        const savedClassId = Number(
          (result && result.class && result.class.id) || this.data.id || 0
        )
        if (savedClassId) {
          // 班级一旦创建成功，立即写入 id 并切为编辑态，防止后续步骤异常重试时重复创建同名班级
          if (!this.data.id || this.data.isNew) {
            this.setData({ id: savedClassId, isNew: false })
          }
          // 1. 先保存勾选的已有学生名单
          await api.put('/api/classes/' + savedClassId + '/members', {
            student_ids: this.data.selectedStudentIds || []
          })
          // 2. 如果还顺手粘贴了新学生，按学校分组创建并自动加入本班
          if (this.data.parsedStudents && this.data.parsedStudents.length) {
            const bySchool = new Map()
            this.data.parsedStudents.forEach((stu) => {
              const sKey = stu.school || String(this.data.studentSchool || '').trim()
              if (!bySchool.has(sKey)) bySchool.set(sKey, [])
              bySchool.get(sKey).push(stu.name)
            })
            const entries = Array.from(bySchool.entries())
            const mergedSelected = new Set(
              (this.data.selectedStudentIds || []).map((id) => Number(id))
            )
            let remainingStudents = [...this.data.parsedStudents]
            for (let i = 0; i < entries.length; i += 1) {
              const [schoolVal, namesList] = entries[i]
              const createRes = await api.post('/api/students', {
                names: namesList.join('\n'),
                school: schoolVal,
                grade: String(this.data.form.grade || '').trim(),
                contact: '',
                class_ids: [savedClassId]
              })
              if (createRes && Array.isArray(createRes.student_ids)) {
                createRes.student_ids.forEach((sid) =>
                  mergedSelected.add(Number(sid))
                )
              }
              remainingStudents = remainingStudents.filter(
                (stu) =>
                  (stu.school || String(this.data.studentSchool || '').trim()) !==
                  schoolVal
              )
              this.setData({
                selectedStudentIds: Array.from(mergedSelected),
                parsedStudents: remainingStudents,
                studentNamesRaw: remainingStudents
                  .map((s) => (s.school ? s.name + ' ' + s.school : s.name))
                  .join('\n')
              })
            }
          }
        }
      }
      if (wx.vibrateShort) {
        wx.vibrateShort({ type: 'light' })
      }
      wx.showToast({
        title: '班级与名单已保存',
        icon: 'success'
      })
      setTimeout(() => wx.navigateBack(), 450)
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
