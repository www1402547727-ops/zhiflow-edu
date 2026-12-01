const assert = require('assert')
const fs = require('fs')
const path = require('path')

const root = path.join(__dirname, '..', 'pages', 'grade-detail')
const script = fs.readFileSync(path.join(root, 'grade-detail.js'), 'utf8')
const template = fs.readFileSync(path.join(root, 'grade-detail.wxml'), 'utf8')

assert(
  script.indexOf("mediaItem.kind === 'sheet'") >= 0,
  '学生展开区域只能保留答题卡，不能重复展示考试试卷'
)
assert(
  script.indexOf('expandedSheetStudentIndex: -1') >= 0,
  '答题卡默认必须处于收起状态'
)
assert(
  script.indexOf('toggleStudentSheets(event)') >= 0,
  '答题卡应提供展开与收起操作'
)
assert(
  template.indexOf('上传答题卡（最多 8 张）') < 0,
  '学生操作按钮应缩短为“上传答题卡”'
)
assert(
  template.indexOf('>上传答题卡</button>') >= 0,
  '录入成绩旁边应显示上传答题卡入口'
)
assert(
  template.indexOf('bindtap="toggleStudentSheets"') >= 0,
  '答题卡区域需要点击后才展开'
)
assert(
  template.indexOf('wx:if="{{expandedSheetStudentIndex === studentIndex}}"') >= 0,
  '未展开时不应直接显示答题卡照片'
)

console.log('grade detail layout tests passed')
