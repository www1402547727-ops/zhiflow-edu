const ACTIVE_STATUSES = ['待上课', '已上课']

const OVERVIEW = {
  mode: 'overview',
  pageHorizontalRpx: 64,
  axisWidthPt: 30,
  headHeightPt: 48,
  targetTotalHeightPt: 360,
  gapThresholdMinutes: 120,
  gapHeightPt: 20,
  minHourHeightPt: 24,
  maxHourHeightPt: 44,
  textColumnThresholdPt: 48
}

const DETAIL = {
  mode: 'detail',
  axisWidthPt: 52,
  dayWidthPt: 104,
  headHeightPt: 56,
  hourHeightPt: 64,
  gapThresholdMinutes: 120,
  gapHeightPt: 28
}

const PINCH = {
  minScale: 1,
  maxScale: 2.1
}

function numberValue(value, fallback) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function round(value, digits) {
  const factor = Math.pow(10, digits || 0)
  return Math.round(value * factor) / factor
}

function timeMinutes(value) {
  const parts = String(value || '00:00').split(':')
  return numberValue(parts[0], 0) * 60 + numberValue(parts[1], 0)
}

function minuteLabel(value) {
  const safe = Math.max(0, Math.min(24 * 60, numberValue(value, 0)))
  const hour = Math.floor(safe / 60)
  const minute = Math.round(safe % 60)
  return String(hour).padStart(2, '0') + ':' + String(minute).padStart(2, '0')
}

function clampPinchScale(value) {
  return Math.max(
    PINCH.minScale,
    Math.min(PINCH.maxScale, numberValue(value, PINCH.minScale))
  )
}

function touchDistance(touches) {
  if (!touches || touches.length < 2) return 0
  const deltaX = numberValue(touches[1].clientX, 0) - numberValue(touches[0].clientX, 0)
  const deltaY = numberValue(touches[1].clientY, 0) - numberValue(touches[0].clientY, 0)
  return Math.sqrt(deltaX * deltaX + deltaY * deltaY)
}

function pinchScale(startScale, startDistance, currentDistance) {
  const safeStartScale = clampPinchScale(startScale)
  if (startDistance <= 0 || currentDistance <= 0) return safeStartScale
  return clampPinchScale(safeStartScale * (currentDistance / startDistance))
}

function pinchScrollLeft(options) {
  const startScale = clampPinchScale(options.startScale)
  const nextScale = clampPinchScale(options.nextScale)
  const focalX = Math.max(0, numberValue(options.focalX, 0))
  const startScrollLeft = Math.max(0, numberValue(options.startScrollLeft, 0))
  const contentWidth = Math.max(0, numberValue(options.contentWidth, 0))
  const viewportWidth = Math.max(1, numberValue(options.viewportWidth, 1))
  const contentX = (startScrollLeft + focalX) / startScale
  const maximum = Math.max(0, contentWidth * nextScale - viewportWidth)
  return Math.max(0, Math.min(maximum, contentX * nextScale - focalX))
}

function toRpx(value, rpxPerPt) {
  return round(numberValue(value, 0) * rpxPerPt, 2)
}

function normalizeCourses(courses, dateIndex) {
  return (courses || [])
    .filter((course) => ACTIVE_STATUSES.indexOf(course.status) >= 0)
    .filter((course) => dateIndex[course.plan_date] !== undefined)
    .map((course) => {
      const start = timeMinutes(course.start)
      const parsedEnd = timeMinutes(course.end)
      const end = parsedEnd > start ? parsedEnd : start + 30
      return {
        course,
        dayIndex: dateIndex[course.plan_date],
        start,
        end
      }
    })
}

function maxConcurrent(intervals) {
  const events = []
  intervals.forEach((interval) => {
    events.push({ minute: interval.start, delta: 1 })
    events.push({ minute: interval.end, delta: -1 })
  })
  events.sort((left, right) => {
    if (left.minute !== right.minute) return left.minute - right.minute
    return left.delta - right.delta
  })
  let current = 0
  let maximum = 0
  events.forEach((event) => {
    current += event.delta
    maximum = Math.max(maximum, current)
  })
  return maximum
}

function overlapClusters(intervals) {
  const sorted = intervals.slice().sort((left, right) => {
    if (left.start !== right.start) return left.start - right.start
    return left.end - right.end
  })
  const clusters = []
  let current = null
  sorted.forEach((interval) => {
    if (!current || interval.start >= current.end) {
      current = {
        start: interval.start,
        end: interval.end,
        intervals: [interval]
      }
      clusters.push(current)
      return
    }
    current.end = Math.max(current.end, interval.end)
    current.intervals.push(interval)
  })
  clusters.forEach((cluster) => {
    const laneEnds = []
    cluster.intervals.forEach((interval) => {
      let lane = laneEnds.findIndex((end) => end <= interval.start)
      if (lane < 0) {
        lane = laneEnds.length
        laneEnds.push(interval.end)
      } else {
        laneEnds[lane] = interval.end
      }
      interval.lane = lane
    })
    cluster.laneCount = Math.max(1, laneEnds.length)
  })
  return clusters
}

function buildColumnWeights(days, normalized) {
  return days.map((day, index) => {
    const intervals = normalized
      .filter((item) => item.dayIndex === index)
      .map((item) => ({ start: item.start, end: item.end }))
    if (!intervals.length) {
      return {
        ...day,
        weight: 0.4,
        parallelCount: 0,
        hasCourse: false
      }
    }
    const parallelCount = maxConcurrent(intervals)
    return {
      ...day,
      weight: Math.min(2.5, 1 + Math.max(0, parallelCount - 1) * 0.6),
      parallelCount,
      hasCourse: true
    }
  })
}

function layoutColumns(weightedDays, bodyWidth, rpxPerPt) {
  const totalWeight = weightedDays.reduce((sum, day) => sum + day.weight, 0)
  let left = 0
  return weightedDays.map((day) => {
    const width = totalWeight ? (bodyWidth * day.weight) / totalWeight : bodyWidth
    const column = {
      ...day,
      left: round(left, 2),
      width: round(width, 2),
      leftRpx: toRpx(left, rpxPerPt),
      widthRpx: toRpx(width, rpxPerPt)
    }
    left += width
    return column
  })
}

function layoutDetailColumns(days, rpxPerPt) {
  return days.map((day, index) => ({
    ...day,
    weight: 1,
    parallelCount: 1,
    hasCourse: Boolean(day.count),
    left: index * DETAIL.dayWidthPt,
    width: DETAIL.dayWidthPt,
    leftRpx: toRpx(index * DETAIL.dayWidthPt, rpxPerPt),
    widthRpx: toRpx(DETAIL.dayWidthPt, rpxPerPt)
  }))
}

function buildTimeBands(normalized, mode) {
  if (!normalized.length) {
    return {
      bands: [],
      hourHeight: 0,
      bodyHeight: 0
    }
  }
  const config = mode === 'detail' ? DETAIL : OVERVIEW
  const lower = Math.min.apply(
    null,
    normalized.map((item) => item.start)
  )
  const upper = Math.max.apply(
    null,
    normalized.map((item) => item.end)
  )
  const boundarySet = new Set([lower, upper])
  normalized.forEach((item) => {
    boundarySet.add(Math.max(lower, item.start))
    boundarySet.add(Math.min(upper, item.end))
  })
  const boundaries = Array.from(boundarySet).sort((left, right) => left - right)
  const segments = []
  for (let index = 0; index < boundaries.length - 1; index += 1) {
    const start = boundaries[index]
    const end = boundaries[index + 1]
    if (end <= start) continue
    const hasCourse = normalized.some(
      (item) => item.start < end && item.end > start
    )
    segments.push({
      start,
      end,
      duration: end - start,
      hasCourse
    })
  }

  const bands = []
  segments.forEach((segment) => {
    const previous = bands[bands.length - 1]
    if (
      previous &&
      previous.hasCourse === segment.hasCourse &&
      previous.end === segment.start
    ) {
      previous.end = segment.end
      previous.duration = previous.end - previous.start
      return
    }
    bands.push({ ...segment })
  })

  bands.forEach((band) => {
    band.isGap =
      !band.hasCourse && band.duration >= config.gapThresholdMinutes
  })

  let hourHeight
  if (mode === 'detail') {
    hourHeight = DETAIL.hourHeightPt
  } else {
    const shortest = Math.min.apply(
      null,
      normalized.map((item) => Math.max(45, item.end - item.start))
    )
    const shortestHours = Math.max(shortest, 45) / 60
    const baseHourHeight = 30 / shortestHours
    const targetBodyHeight =
      OVERVIEW.targetTotalHeightPt - OVERVIEW.headHeightPt
    const normalMinutes = bands
      .filter((band) => !band.isGap)
      .reduce((sum, band) => sum + band.duration, 0)
    const compressedHeight =
      bands.filter((band) => band.isGap).length * OVERVIEW.gapHeightPt
    const availableNormalHeight = targetBodyHeight - compressedHeight
    const fittedHeight =
      normalMinutes > 0
        ? availableNormalHeight / (normalMinutes / 60)
        : baseHourHeight
    hourHeight = Math.min(baseHourHeight, fittedHeight)
    hourHeight = Math.max(
      OVERVIEW.minHourHeightPt,
      Math.min(OVERVIEW.maxHourHeightPt, hourHeight)
    )
  }

  let top = 0
  bands.forEach((band, index) => {
    band.height = band.isGap
      ? config.gapHeightPt
      : (band.duration / 60) * hourHeight
    band.height = round(band.height, 1)
    band.top = round(top, 1)
    band.label = band.isGap
      ? minuteLabel(band.start) + '-' + minuteLabel(band.end) + ' 空档'
      : minuteLabel(band.start)
    band.showLabel = band.isGap || index === 0 || band.start % 60 === 0
    top += band.height
  })

  return {
    bands,
    hourHeight: round(hourHeight, 1),
    bodyHeight: round(top, 1)
  }
}

function minuteToTop(minute, bands, bodyHeight) {
  if (!bands.length) return 0
  if (minute <= bands[0].start) return 0
  for (let index = 0; index < bands.length; index += 1) {
    const band = bands[index]
    const isLast = index === bands.length - 1
    if (minute < band.end || (isLast && minute <= band.end)) {
      const ratio = (minute - band.start) / Math.max(1, band.end - band.start)
      return band.top + band.height * ratio
    }
  }
  return bodyHeight
}

function buildBlocks(normalized, columns, bands, bodyHeight, mode, rpxPerPt) {
  const blocks = []
  columns.forEach((column) => {
    const dayIntervals = normalized.filter(
      (item) => item.dayIndex === column.index
    )
    const clusters = overlapClusters(dayIntervals)
    clusters.forEach((cluster) => {
      cluster.intervals.forEach((item) => {
        const top = minuteToTop(item.start, bands, bodyHeight)
        const bottom = minuteToTop(item.end, bands, bodyHeight)
        const laneWidth =
          (Math.max(1, column.width - 4) / Math.max(1, cluster.laneCount))
        const left =
          column.left + 2 + Math.max(0, item.lane) * laneWidth
        const width = Math.max(6, laneWidth - 2)
        const rawHeight = bottom - top
        const verticalInset = Math.min(2, rawHeight / 4)
        const blockHeight = Math.max(1, rawHeight - verticalInset * 2)
        const showText =
          mode === 'detail'
            ? laneWidth >= 38 && rawHeight >= 18
            : column.width >= OVERVIEW.textColumnThresholdPt &&
              laneWidth >= 34 &&
              rawHeight >= 16
        const course = item.course
        blocks.push({
          id: course.id,
          subject: course.subject || course.target_name || '课程',
          subjectClass: course.subjectClass,
          targetTypeLabel: course.target_type_label || '',
          location: course.location || '',
          startText: course.start || minuteLabel(item.start),
          timeText: (course.start || '') + '–' + (course.end || ''),
          blockClass: course.status === '已上课' ? 'timetable-course--done' : '',
          showText,
          showDetail: mode === 'detail',
          top: round(top, 2),
          left: round(left, 2),
          width: round(width, 2),
          height: round(blockHeight, 2),
          style:
            'left:' +
            toRpx(left, rpxPerPt) +
            'rpx;top:' +
            toRpx(top, rpxPerPt) +
            'rpx;width:' +
            toRpx(width, rpxPerPt) +
            'rpx;height:' +
            toRpx(blockHeight, rpxPerPt) +
            'rpx;'
        })
      })
    })
  })
  return blocks
}

function buildCourseTimetable(options) {
  const rangeDays = options.days || []
  const mode = options.mode === 'detail' ? 'detail' : 'overview'
  const viewportWidthPt = Math.max(280, numberValue(options.viewportWidthPt, 375))
  const rpxPerPt = numberValue(options.rpxPerPt, 2)
  const days = rangeDays.map((day, index) => ({
    ...day,
    index,
    month: Number(String(day.date).slice(5, 7)),
    day: Number(String(day.date).slice(8, 10)),
    count: (options.courses || []).filter(
      (course) =>
        course.plan_date === day.date &&
        ACTIVE_STATUSES.indexOf(course.status) >= 0
    ).length
  }))
  const dateIndex = {}
  days.forEach((day) => {
    dateIndex[day.date] = day.index
  })
  const normalized = normalizeCourses(options.courses, dateIndex)
  const weightedDays = buildColumnWeights(days, normalized)
  const config = mode === 'detail' ? DETAIL : OVERVIEW
  const bodyWidth =
    mode === 'detail'
      ? Math.max(days.length, 7) * DETAIL.dayWidthPt
      : Math.max(
          1,
          viewportWidthPt -
            OVERVIEW.pageHorizontalRpx / rpxPerPt -
            OVERVIEW.axisWidthPt
        )
  const columns =
    mode === 'detail'
      ? layoutDetailColumns(weightedDays, rpxPerPt)
      : layoutColumns(weightedDays, bodyWidth, rpxPerPt)
  const timeline = buildTimeBands(normalized, mode)
  const blocks = buildBlocks(
    normalized,
    columns,
    timeline.bands,
    timeline.bodyHeight,
    mode,
    rpxPerPt
  )
  const bodyStart = config.axisWidthPt
  const totalWidthPt = bodyStart + bodyWidth
  const totalHeightPt = normalized.length
    ? config.headHeightPt + timeline.bodyHeight
    : 0
  const todayColumn = columns.find((column) => column.is_today)

  return {
    mode,
    isDetail: mode === 'detail',
    days: columns,
    columns,
    rows: timeline.bands.map((band) => ({
      ...band,
      topRpx: toRpx(band.top, rpxPerPt),
      heightRpx: toRpx(band.height, rpxPerPt)
    })),
    blocks,
    horizontal: mode === 'detail' && totalWidthPt > viewportWidthPt,
    width: round(bodyWidth, 2),
    totalWidth: round(totalWidthPt, 2),
    totalHeight: round(totalHeightPt, 2),
    bodyHeight: round(timeline.bodyHeight, 2),
    axisWidth: config.axisWidthPt,
    headHeight: config.headHeightPt,
    hourHeight: timeline.hourHeight,
    widthRpx: toRpx(bodyWidth, rpxPerPt),
    totalWidthRpx: toRpx(totalWidthPt, rpxPerPt),
    totalHeightRpx: toRpx(totalHeightPt, rpxPerPt),
    axisWidthRpx: toRpx(config.axisWidthPt, rpxPerPt),
    headHeightRpx: toRpx(config.headHeightPt, rpxPerPt),
    bodyHeightRpx: toRpx(timeline.bodyHeight, rpxPerPt),
    todayColumnStyle: todayColumn
      ? 'left:' +
        todayColumn.leftRpx +
        'rpx;width:' +
        todayColumn.widthRpx +
        'rpx;'
      : '',
    metrics: {
      viewportWidthPt: round(viewportWidthPt, 2),
      bodyWidthPt: round(bodyWidth, 2),
      totalWidthPt: round(totalWidthPt, 2),
      columnWidthsPt: columns.map((column) => round(column.width, 1)),
      columnWeights: columns.map((column) => round(column.weight, 1)),
      hourHeightPt: round(timeline.hourHeight, 1),
      bodyHeightPt: round(timeline.bodyHeight, 1),
      totalHeightPt: round(totalHeightPt, 1),
      compressedGapCount: timeline.bands.filter((band) => band.isGap).length,
      shortestLessonMinutes: normalized.length
        ? Math.min.apply(
            null,
            normalized.map((item) => item.end - item.start)
          )
        : 0
    }
  }
}

module.exports = {
  ACTIVE_STATUSES,
  OVERVIEW,
  DETAIL,
  PINCH,
  timeMinutes,
  minuteLabel,
  clampPinchScale,
  touchDistance,
  pinchScale,
  pinchScrollLeft,
  buildCourseTimetable
}
