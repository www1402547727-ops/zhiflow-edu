const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const format = require('../../utils/format')

function cleanPart(value) {
  return String(value || '').trim()
}

function generatedExamName(form, existingNames) {
  const school = cleanPart(form.school)
  const grade = cleanPart(form.grade)
  const subject = cleanPart(form.subject)
  if (!school || !grade || !subject) return ''
  const category = cleanPart(form.category) || '未分类'
  const base = [
    cleanPart(form.exam_date),
    school,
    grade,
    subject,
    category
  ].filter(Boolean).join(' · ')
  let candidate = base
  let sequence = 2
  while (existingNames.has(candidate)) {
    candidate = base + '（' + sequence + '）'
    sequence += 1
  }
  return candidate
}

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    isNew: true,
    loading: true,
    saving: false,
    categories: [],
    categoryIndex: 0,
    categoryLabel: '未分类',
    classes: [],
    classIndex: 0,
    classLabel: '不关联班级（推荐）',
    generatedNamePreview: '',
    form: {
      name: '',
      exam_date: format.localDate(),
      subject: '',
      full_score: 100,
      school: '',
      grade: '',
      category: '',
      class_id: null
    }
  },

  onLoad(options) {
    const id = options.id ? Number(options.id) : null
    this.setData({ id, isNew: !id })
    wx.setNavigationBarTitle({ title: id ? '编辑考试' : '新建考试' })
    this.load()
  },

  async load() {
    try {
      const [examData, targetData] = await Promise.all([
        api.get('/api/exams'),
        api.get('/api/targets')
      ])
      this._existingExamNames = new Set(
        (examData.items || []).map((item) => cleanPart(item.name))
      )
      const categories = [
        { id: '', name: '未分类' },
        ...(examData.categories || [])
      ]
      const classes = [
        { id: null, name: '不关联班级（推荐）' },
        ...(targetData.classes || [])
      ]
      let form = this.data.form
      if (this.data.id) {
        const exam = (examData.items || []).find(
          (item) => Number(item.id) === this.data.id
        )
        if (!exam) throw new Error('考试不存在')
        form = {
          name: exam.name || '',
          exam_date: exam.exam_date || format.localDate(),
          subject: exam.subject || '',
          full_score: exam.full_score || 100,
          school: exam.school || '',
          grade: exam.grade || '',
          category: exam.category || '',
          class_id: exam.class_id || null
        }
      }
      let categoryIndex = categories.findIndex(
        (item) => String(item.name) === String(form.category || '未分类')
      )
      if (categoryIndex < 0) categoryIndex = 0
      let classIndex = classes.findIndex(
        (item) => Number(item.id || 0) === Number(form.class_id || 0)
      )
      if (classIndex < 0) classIndex = 0
      this.setData({
        categories,
        classes,
        categoryIndex,
        classIndex,
        categoryLabel: categories[categoryIndex].name,
        classLabel: classes[classIndex].name,
        form,
        generatedNamePreview: this.data.id ? form.name : '',
        loading: false
      }, () => this.updateGeneratedNamePreview())
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  onInput(event) {
    this.setData({
      ['form.' + event.currentTarget.dataset.field]: event.detail.value
    }, () => this.updateGeneratedNamePreview())
  },

  chooseDate(event) {
    this.setData({ 'form.exam_date': event.detail.value }, () =>
      this.updateGeneratedNamePreview()
    )
  },

  chooseCategory(event) {
    const index = Number(event.detail.value)
    this.setData({
      categoryIndex: index,
      categoryLabel: this.data.categories[index].name,
      'form.category': this.data.categories[index].id
        ? this.data.categories[index].name
        : ''
    }, () => this.updateGeneratedNamePreview())
  },

  updateGeneratedNamePreview() {
    if (!this.data.isNew) return
    const taken = new Set(
      Array.from(this._existingExamNames || []).filter(
        (name) => name !== cleanPart(this.data.form.name)
      )
    )
    this.setData({
      generatedNamePreview: generatedExamName(this.data.form, taken)
    })
  },

  chooseClass(event) {
    const index = Number(event.detail.value)
    this.setData({
      classIndex: index,
      classLabel: this.data.classes[index].name,
      'form.class_id': this.data.classes[index].id || null
    })
  },

  async save() {
    if (!cleanPart(this.data.form.school)) {
      wx.showToast({ title: '请填写学校', icon: 'none' })
      return
    }
    if (!cleanPart(this.data.form.grade)) {
      wx.showToast({ title: '请填写年级', icon: 'none' })
      return
    }
    if (!cleanPart(this.data.form.subject)) {
      wx.showToast({ title: '请填写科目', icon: 'none' })
      return
    }
    this.setData({ saving: true })
    try {
      const generatedName = generatedExamName(
        this.data.form,
        this._existingExamNames || new Set()
      )
      const payload = {
        ...this.data.form,
        name: this.data.isNew ? generatedName : this.data.form.name,
        full_score: Number(this.data.form.full_score || 0),
        class_id: this.data.form.class_id || null
      }
      if (this.data.id) {
        await api.put('/api/exams/' + this.data.id, payload)
      } else {
        await api.post('/api/exams', payload)
      }
      wx.showToast({ title: '考试已保存', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 450)
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ saving: false })
    }
  }
})
