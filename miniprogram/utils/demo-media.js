const DEMO_PAPER = {
  name: '演示数学试卷.png',
  kind: 'paper',
  preview_path: '/assets/demo/demo-exam-paper.png',
  can_view: true,
  demo_media: true
}

const DEMO_SHEET = {
  name: '演示数学答题卡.png',
  kind: 'sheet',
  preview_path: '/assets/demo/demo-answer-sheet.png',
  can_view: true,
  demo_media: true
}

function withDemoMedia(items, kinds, context) {
  const media = (items || []).slice()
  const options = context || {}
  ;(kinds || []).forEach((kind) => {
    if (media.some((item) => item && item.kind === kind)) return
    const sample = kind === 'paper' ? DEMO_PAPER : DEMO_SHEET
    media.push({
      ...sample,
      exam_id: options.examId || null,
      student_id: options.studentId || null
    })
  })
  return media
}

module.exports = {
  withDemoMedia
}
