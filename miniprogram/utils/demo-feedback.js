const WEEKDAY_LABELS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function pad2(value) {
  return String(value).padStart(2, '0')
}

function localDate(date) {
  return [
    date.getFullYear(),
    pad2(date.getMonth() + 1),
    pad2(date.getDate())
  ].join('-')
}

function dateLabel(date) {
  return (
    date.getMonth() +
    1 +
    '月' +
    date.getDate() +
    '日 ' +
    WEEKDAY_LABELS[date.getDay()]
  )
}

function daysAgo(count) {
  const value = new Date()
  value.setHours(12, 0, 0, 0)
  value.setDate(value.getDate() - count)
  return value
}

function createFeedback(options) {
  const courseDate = daysAgo(options.daysAgo)
  return {
    feedback_id: options.feedbackId,
    plan_id: options.planId,
    demo_feedback: true,
    content: options.content,
    published_at: localDate(courseDate) + ' 20:30',
    course: {
      id: options.planId,
      subject: '数学',
      target_type: options.targetType,
      target_type_label: options.targetTypeLabel,
      target_name: options.targetName,
      plan_date: localDate(courseDate),
      date_label: dateLabel(courseDate),
      start: options.start,
      end: options.end,
      time_label: options.start + '–' + options.end,
      status: '已上课',
      feedback_status: 'published'
    }
  }
}

const demoGuardianFeedbacks = [
  createFeedback({
    feedbackId: 9101,
    planId: -101,
    daysAgo: 2,
    start: '19:00',
    end: '20:00',
    targetType: '一对一',
    targetTypeLabel: '一对一',
    targetName: '演示学生甲',
    content:
      '本节课重点复习了二次函数图像与参数关系。课堂练习完成度不错，已经能主动画草图判断开口和顶点；下一步继续巩固含参数的分类讨论，做题时记得先把条件圈出来。'
  }),
  createFeedback({
    feedbackId: 9102,
    planId: -102,
    daysAgo: 4,
    start: '09:00',
    end: '10:30',
    targetType: '班级',
    targetTypeLabel: '班级课',
    targetName: '演示数学一班',
    content:
      '本节课完成了全等三角形证明专题。全班对基本判定方法掌握稳定，主要问题是证明步骤书写不够完整。下节课会继续训练条件引用和结论对应，课后请完成讲义第 3、5 题。'
  })
]

const demoCompletedCourses = demoGuardianFeedbacks.map((feedback) => ({
  ...feedback.course,
  demo_feedback_id: feedback.feedback_id
}))

const demoGuardianFeedback = demoGuardianFeedbacks[0]

const extraDemoEnglishFeedback = {
  feedback_id: 9103,
  plan_id: -103,
  demo_feedback: true,
  teacher_name: '张老师',
  content:
    '本节课进行了完形填空上下文逻辑与长难句拆解训练。课堂上对高频词组辨析反应很快，阅读主旨题准确率明显提升；课后请完成练习册 Unit 4 阅读 B 篇，并熟读整理好的 12 个重点短语。',
  published_at: localDate(daysAgo(1)) + ' 18:10',
  course: {
    id: -103,
    subject: '英语',
    teacher_name: '张老师',
    target_type: '一对一',
    target_type_label: '一对一',
    target_name: '演示学生甲',
    plan_date: localDate(daysAgo(1)),
    date_label: dateLabel(daysAgo(1)),
    start: '16:00',
    end: '17:30',
    time_label: '16:00–17:30',
    status: '已上课',
    feedback_status: 'published'
  }
}

function getDemoGuardianFeedback(feedbackId) {
  const targetId = Number(feedbackId || 0)
  if (targetId === 9103) return extraDemoEnglishFeedback
  if (!targetId) return demoGuardianFeedback
  return (
    demoGuardianFeedbacks.find(
      (feedback) => Number(feedback.feedback_id) === targetId
    ) || demoGuardianFeedback
  )
}

module.exports = {
  demoCompletedCourses,
  demoGuardianFeedback,
  demoGuardianFeedbacks,
  getDemoGuardianFeedback
}
