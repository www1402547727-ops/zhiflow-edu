const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    examId: null,
    studentId: null,
    exam: {},
    student: {},
    statuses: ['未录入', '已录入', '缺考'],
    statusIndex: 0,
    form: {
      score: '',
      status: '未录入',
      wrong_qs: '',
      reasons: '',
      knowledge: '',
      note: ''
    },
    parseText: '',
    parsing: false,
    saving: false,
    loading: true,
    loadError: ''
  },

  onLoad(options) {
    this._formDraft = { ...this.data.form }
    this._parseTextDraft = ''
    this.setData({
      examId: Number(options.examId),
      studentId: Number(options.studentId)
    })
    this.load()
  },

  currentForm() {
    return {
      ...this.data.form,
      ...(this._formDraft || {})
    }
  },

  currentParseText() {
    return typeof this._parseTextDraft === 'string'
      ? this._parseTextDraft
      : String(this.data.parseText || '')
  },

  async load() {
    this.setData({ loading: true, loadError: '' })
    try {
      const [data, report] = await Promise.all([
        api.get('/api/grades/' + this.data.examId),
        api
          .get('/api/student-report/' + this.data.studentId)
          .catch(() => ({ items: [] }))
      ])
      const student = (data.students || []).find(
        (item) => Number(item.id) === this.data.studentId
      )
      if (!student) throw new Error('学生不在本场考试名单中')
      const scoreDetail = (report.items || []).find(
        (item) =>
          Number(item.exam_id || item.id) === Number(this.data.examId)
      )
      const detail = scoreDetail
        ? {
            ...student,
            wrong_qs: scoreDetail.wrong_qs || '',
            reasons: scoreDetail.reasons || '',
            knowledge: scoreDetail.knowledge || '',
            note: scoreDetail.note || ''
          }
        : student
      const status = detail.status || '未录入'
      const statusIndex = Math.max(0, this.data.statuses.indexOf(status))
      const form = {
        score:
          detail.score === null || detail.score === undefined
            ? ''
            : String(detail.score),
        status,
        wrong_qs: detail.wrong_qs || '',
        reasons: detail.reasons || '',
        knowledge: detail.knowledge || '',
        note: detail.note || ''
      }
      this._formDraft = { ...form }
      this.setData({
        exam: data.exam || {},
        student: detail,
        statusIndex,
        form,
        loading: false
      })
      wx.setNavigationBarTitle({ title: detail.name + '成绩' })
    } catch (error) {
      this.setData({
        loading: false,
        loadError: error.message || '成绩详情加载失败，请重试'
      })
    }
  },

  onInput(event) {
    const field = event.currentTarget.dataset.field
    const value = event.detail ? event.detail.value : ''
    if (!field) return
    const form = this.currentForm()
    form[field] = value
    let statusIndex = this.data.statusIndex
    if (field === 'score' && String(value || '').trim()) {
      form.status = '已录入'
      statusIndex = this.data.statuses.indexOf('已录入')
    }
    this._formDraft = form
    if (field === 'score' && form.status === '已录入') {
      this.setData({
        'form.score': value,
        'form.status': '已录入',
        statusIndex
      })
      return
    }
    this.setData({
      ['form.' + field]: value
    })
  },

  chooseStatus(event) {
    const index = Number(event.detail.value)
    const status = this.data.statuses[index]
    this._formDraft = {
      ...this.currentForm(),
      status
    }
    this.setData({
      statusIndex: index,
      'form.status': status
    })
  },

  onParseInput(event) {
    const value = event.detail ? event.detail.value : ''
    this._parseTextDraft = value
    this.setData({ parseText: value })
  },

  async parseText() {
    const quickText = this.currentParseText()
    if (!String(quickText || '').trim()) {
      wx.showToast({ title: '先粘贴分析文字', icon: 'none' })
      return
    }
    if (this.data.loading || this.data.loadError) {
      wx.showToast({ title: '成绩表单尚未加载', icon: 'none' })
      return
    }
    if (this.data.parsing) return
    this.setData({ parsing: true })
    try {
      const data = await api.post('/api/parse-grade-text', {
        text: quickText
      })
      const hasContent =
        Boolean(
          String(data.wrong_qs || '').trim() ||
            String(data.reasons || '').trim() ||
            String(data.knowledge || '').trim() ||
            String(data.note || '').trim()
        ) ||
        (data.score !== null && data.score !== undefined)
      if (!hasContent) {
        wx.showToast({ title: '未识别到可填内容', icon: 'none' })
        return
      }
      const currentForm = this.currentForm()
      const form = {
        ...currentForm,
        wrong_qs: data.wrong_qs || currentForm.wrong_qs,
        reasons: data.reasons || currentForm.reasons,
        knowledge: data.knowledge || currentForm.knowledge,
        note: data.note || currentForm.note
      }
      if (data.score !== null && data.score !== undefined) {
        form.score = String(data.score)
        form.status = '已录入'
      }
      const nextData = { form }
      if (form.status === '已录入') {
        nextData.statusIndex = this.data.statuses.indexOf('已录入')
      }
      this._formDraft = { ...form }
      this.setData(nextData, () => {
        if (wx.hideKeyboard) wx.hideKeyboard()
        wx.pageScrollTo({ scrollTop: 0, duration: 260 })
        wx.showToast({ title: '已填入上方表单', icon: 'success' })
      })
    } catch (error) {
      wx.showToast({ title: error.message || '填写失败', icon: 'none' })
    } finally {
      this.setData({ parsing: false })
    }
  },

  async buildSaveForm() {
    const form = this.currentForm()
    const quickText = String(this.currentParseText() || '').trim()
    if (!quickText) return form

    let parsed = {}
    try {
      parsed = await api.post('/api/parse-grade-text', { text: quickText })
    } catch (error) {
      parsed = { note: quickText }
    }
    const hasParsedContent = Boolean(
      String(parsed.wrong_qs || '').trim() ||
        String(parsed.reasons || '').trim() ||
        String(parsed.knowledge || '').trim() ||
        String(parsed.note || '').trim() ||
        (parsed.score !== null && parsed.score !== undefined)
    )
    if (!hasParsedContent) {
      form.note = [String(form.note || '').trim(), quickText]
        .filter(Boolean)
        .join('\n')
      return form
    }

    form.wrong_qs = parsed.wrong_qs || form.wrong_qs
    form.reasons = parsed.reasons || form.reasons
    form.knowledge = parsed.knowledge || form.knowledge
    form.note = parsed.note || form.note
    if (
      parsed.score !== null &&
      parsed.score !== undefined &&
      form.status !== '缺考'
    ) {
      form.score = String(parsed.score)
      form.status = '已录入'
    }
    return form
  },

  async verifyAnalysisSaved(payload) {
    const fields = ['wrong_qs', 'reasons', 'knowledge', 'note']
    const expected = fields.filter((field) =>
      String(payload[field] || '').trim()
    )
    if (!expected.length) return

    const report = await api.get(
      '/api/student-report/' + this.data.studentId
    )
    const detail = (report.items || []).find(
      (item) =>
        Number(item.exam_id || item.id) === Number(this.data.examId)
    )
    if (!detail) {
      throw new Error('成绩已提交，但分析内容核验失败，请重新打开检查')
    }
    const normalize = (value) =>
      String(value || '')
        .replace(/\s+/g, ' ')
        .trim()
    const mismatch = expected.some(
      (field) =>
        normalize(detail[field]) !== normalize(payload[field])
    )
    if (mismatch) {
      throw new Error('分析内容未保存成功，请重试')
    }
  },

  async save() {
    this.setData({ saving: true })
    try {
      const form = await this.buildSaveForm()
      const score = String(form.score || '').trim()
      const status =
        form.status === '缺考'
          ? '缺考'
          : score
            ? '已录入'
            : form.status
      if (status !== '缺考' && !score) {
        wx.showToast({ title: '请填写分数或选择缺考', icon: 'none' })
        return
      }
      this.setData({
        form,
        'form.status': status,
        statusIndex: this.data.statuses.indexOf(status)
      })
      this._formDraft = {
        ...form,
        status
      }
      const payload = {
        score: form.score,
        status,
        wrong_qs: form.wrong_qs,
        reasons: form.reasons,
        knowledge: form.knowledge,
        note: form.note
      }
      await api.put(
        '/api/grades/' +
          this.data.examId +
          '/students/' +
          this.data.studentId,
        payload
      )
      await this.verifyAnalysisSaved(payload)
      wx.showToast({ title: '成绩与分析已保存', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 450)
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
