const assert = require('assert')
const fs = require('fs')
const path = require('path')

const studentsJs = fs.readFileSync(
  path.join(__dirname, '../pages/students/students.js'),
  'utf8'
)
const loginJs = fs.readFileSync(
  path.join(__dirname, '../pages/login/login.js'),
  'utf8'
)
const apiJs = fs.readFileSync(
  path.join(__dirname, '../utils/api.js'),
  'utf8'
)
const targetEditJs = fs.readFileSync(
  path.join(__dirname, '../pages/target-edit/target-edit.js'),
  'utf8'
)
const coursesJs = fs.readFileSync(
  path.join(__dirname, '../pages/courses/courses.js'),
  'utf8'
)
const accountsJs = fs.readFileSync(
  path.join(__dirname, '../pages/accounts/accounts.js'),
  'utf8'
)
const studentDetailJs = fs.readFileSync(
  path.join(__dirname, '../pages/student-detail/student-detail.js'),
  'utf8'
)
const classMembersJs = fs.readFileSync(
  path.join(__dirname, '../pages/class-members/class-members.js'),
  'utf8'
)
const classMembersWxml = fs.readFileSync(
  path.join(__dirname, '../pages/class-members/class-members.wxml'),
  'utf8'
)

// 1. 本地缓存自动升年级逻辑已移除，改为后端学年升年级
assert.ok(
  !studentsJs.includes('syncSeptemberGradePromotion'),
  'students.js should not mutate student grades via device-local storage'
)
assert.ok(
  studentsJs.includes('data.promoted_count'),
  'students.js should read server-side promoted_count'
)

// 2. 同名孩子必须使用后台唯一 profile_id 判断，不能靠姓名合并
assert.ok(
  loginJs.includes('c.profile_id') && loginJs.includes('uniqueProfileIds'),
  'login.js should group guardian choices strictly by profile_id'
)
assert.ok(
  apiJs.includes('isSameChildProfile') &&
    !apiJs.includes("String(peer.childName || '') === String(user.display_name || '')"),
  'api.js should match same-child peer sessions strictly by profile_id'
)

// 3. 建班成功后立即写入 id 并切换为 isNew: false，防止第 2/3 步失败后重试产生重复班级
assert.ok(
  targetEditJs.includes('this.setData({ id: savedClassId, isNew: false })'),
  'target-edit.js should persist savedClassId before saving members or new students'
)

// 4. 微信登录等待异步 handleWechatResult 完成
assert.ok(
  loginJs.includes('await this.handleWechatResult(result)'),
  'login.js should await handleWechatResult inside wechatLogin'
)

// 5. 批量录入按 姓名+学校+年级 复合键去重，不丢掉不同学校的同名学生
assert.ok(
  studentsJs.includes('studentDedupKey(name, school, fallbackGrade)'),
  'students.js should deduplicate batch students by name + school + grade'
)
assert.ok(
  targetEditJs.includes('studentDedupKey(name, school)'),
  'target-edit.js should deduplicate batch students by name + school'
)

// 6. 家长按老师筛选时，月视图 monthGrid 同步更新
assert.ok(
  coursesJs.includes('monthGrid: this.buildMonthGrid(this.data.anchor, allCourses, this.data.activeDate)') &&
    coursesJs.includes('this.applyFilter(allCourses, this.data.activeDate)'),
  'courses.js changeTeacherFilter should update monthGrid synchronously with filtered allCourses'
)

// 7. 一键生成家长绑定码传 auto_create_account: true，由后端直接自动开户并生成绑定码
assert.ok(
  accountsJs.includes('auto_create_account: true') &&
    studentDetailJs.includes('auto_create_account: true'),
  'guardian invite calls should pass auto_create_account: true'
)

// 8. 统一在学生名册建档（一次录完学校、年级与班课/一对一），班级与一对一页面从名册选人
assert.ok(
  studentsJs.includes('enable_one_to_one') &&
    targetEditJs.includes('selectedOneStudentId') &&
    classMembersJs.includes('goAddStudents') &&
    classMembersWxml.includes('goAddStudents'),
  'unified student entry should support one-step school/one-to-one creation and roster selection'
)

// 9. 高一/高二/高三加入年级选项与独立升年级轨道（初三封顶不强升，高三封顶不变）
const format = require('../utils/format')
assert.ok(
  format.GRADE_LADDER.includes('高一') &&
    format.GRADE_LADDER.includes('高二') &&
    format.GRADE_LADDER.includes('高三'),
  'GRADE_LADDER should include 高一/高二/高三'
)
assert.strictEqual(format.promoteGrade('初二', 1), '初三')
assert.strictEqual(format.promoteGrade('初二', 3), '初三')
assert.strictEqual(format.promoteGrade('初三', 1), '初三')
assert.strictEqual(format.promoteGrade('高一', 1), '高二')
assert.strictEqual(format.promoteGrade('高一', 2), '高三')
assert.strictEqual(format.promoteGrade('高一', 5), '高三')
assert.strictEqual(format.promoteGrade('高二', 1), '高三')
assert.strictEqual(format.promoteGrade('高三', 1), '高三')
assert.strictEqual(format.promoteGrade('高中一年级', 1), '高二')
assert.strictEqual(format.promoteGrade('十二年级', 1), '高三')

// 10. 老师微信一键自主开通登录链路完整
const loginWxml = fs.readFileSync(
  path.join(__dirname, '../pages/login/login.wxml'),
  'utf8'
)
assert.ok(
  apiJs.includes('/api/auth/wechat/register-teacher') &&
    apiJs.includes('registerWechatTeacher') &&
    loginJs.includes('async registerWechatTeacher') &&
    loginJs.includes('await this.handleWechatResult(result)') &&
    loginWxml.includes('bindtap="registerWechatTeacher"') &&
    loginWxml.includes('previewGuardianInvite') &&
    loginWxml.includes('bindWechat'),
  'WeChat one-tap teacher self-registration should wire api.js, login.js, and login.wxml while keeping parent bind and existing teacher bind intact'
)

console.log('all 10 code-review fix assertions passed')
