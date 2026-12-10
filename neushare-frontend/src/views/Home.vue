<template>
  <div class="home-page">
    <section class="hero">
      <el-carousel class="hero-carousel" :interval="6000" arrow="hover" trigger="click">
        <el-carousel-item v-for="(item, index) in banners" :key="index">
          <div
            class="hero-slide"
            :style="{ backgroundImage: `url(${item.imageUrl})` }"
            @click="item.link && router.push(item.link)"
          ></div>
        </el-carousel-item>
      </el-carousel>

      <div class="hero-scrim"></div>

      <div class="hero-overlay">
        <div class="container">
          <div class="hero-content">
            <span class="hero-badge">NEU · 校园学习资料库</span>
            <h1 class="hero-title">
              发现优质
              <span class="hero-title__accent">学习资料</span>
            </h1>
            <p class="hero-subtitle">与同学一起整理课程笔记、真题与资料，让复习更高效。</p>
            <div class="hero-actions">
              <el-button type="primary" size="large" @click="router.push('/resource')">
                <el-icon><Search /></el-icon>浏览资源
              </el-button>
              <el-button size="large" class="hero-btn-ghost" @click="router.push('/upload')">
                <el-icon><Upload /></el-icon>上传分享
              </el-button>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div class="section-title">
            <span class="section-badge">快捷查找</span>
            <h2>按年级学期查找课程资料</h2>
            <p class="section-desc">选择对应的年级学期，快速查找课程相关学习资料</p>
          </div>
        </div>

        <div class="filter-container">
          <div class="grade-grid">
            <button
              v-for="option in gradeSemesterOptions"
              :key="option.key"
              type="button"
              :class="['grade-btn', { 'grade-btn--active': selectedOption === option.key }]"
              @click="selectOption(option.key)"
            >
              <el-icon class="grade-btn__icon"><Reading /></el-icon>
              <span class="grade-btn__label">{{ option.label }}</span>
            </button>
          </div>

          <transition name="slide-fade">
            <div v-if="currentCourses.length > 0" class="courses-panel">
              <div class="courses-header">
                <div class="courses-header-left">
                  <el-icon class="courses-header-icon"><Collection /></el-icon>
                  <span class="courses-title">{{ currentLabel }} 课程</span>
                </div>
                <span class="courses-count">共 {{ currentCourses.length }} 门课程</span>
              </div>
              <div class="courses-grid">
                <button
                  v-for="course in currentCourses"
                  :key="course.id"
                  type="button"
                  class="course-card"
                  @click="goToCourseResources(course)"
                >
                  <el-icon class="course-card__icon"><Document /></el-icon>
                  <span class="course-card__content">
                    <span class="course-card__name">{{ course.name }}</span>
                    <span class="course-card__hint">点击查看资料</span>
                  </span>
                  <el-icon class="course-card__arrow"><ArrowRight /></el-icon>
                </button>
              </div>
            </div>
          </transition>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div class="section-title">
            <span class="section-badge">热门</span>
            <h2>热门资料</h2>
          </div>
          <router-link to="/resource" class="view-more">
            查看更多 <el-icon><ArrowRight /></el-icon>
          </router-link>
        </div>

        <div v-if="hotLoading" class="grid-auto">
          <SkeletonCard v-for="n in 3" :key="`hot-skeleton-${n}`" :rows="2" />
        </div>
        <div v-else-if="hotResources.length > 0" class="grid-auto">
          <ResourceCard
            v-for="resource in hotResources"
            :key="resource.id"
            :resource="resource"
          />
        </div>
        <EmptyState
          v-else
          icon="Document"
          title="暂无热门资料"
          :description="loadFailed ? '数据加载失败，请稍后重试' : '还没有资料被浏览，先上传一份吧'"
        >
          <el-button type="primary" @click="router.push('/upload')">上传资料</el-button>
        </EmptyState>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div class="section-title">
            <span class="section-badge">最新</span>
            <h2>最新资料</h2>
          </div>
          <router-link to="/resource" class="view-more">
            查看更多 <el-icon><ArrowRight /></el-icon>
          </router-link>
        </div>

        <div v-if="latestLoading" class="grid-auto">
          <SkeletonCard v-for="n in 3" :key="`latest-skeleton-${n}`" :rows="2" />
        </div>
        <div v-else-if="latestResources.length > 0" class="grid-auto">
          <ResourceCard
            v-for="resource in latestResources"
            :key="resource.id"
            :resource="resource"
          />
        </div>
        <EmptyState
          v-else
          icon="Clock"
          title="暂无最新资料"
          :description="loadFailed ? '数据加载失败，请稍后重试' : '等待第一位同学分享资料'"
        />
      </div>
    </section>

    <section class="features-section">
      <div class="container">
        <div class="section-header section-header--centered">
          <div class="section-title">
            <span class="section-badge">特色</span>
            <h2>为什么选择 NeuShare</h2>
            <p class="section-desc">为东北大学学子打造的专属学习平台</p>
          </div>
        </div>
        <div class="features-grid">
          <div class="feature-card">
            <div class="feature-card__icon">
              <el-icon><Upload /></el-icon>
            </div>
            <h3>便捷上传</h3>
            <p>一键分享学习资料，支持多种文件格式</p>
          </div>
          <div class="feature-card">
            <div class="feature-card__icon">
              <el-icon><Search /></el-icon>
            </div>
            <h3>智能搜索</h3>
            <p>快速检索所需资料，支持分类筛选</p>
          </div>
          <div class="feature-card">
            <div class="feature-card__icon">
              <el-icon><ChatDotRound /></el-icon>
            </div>
            <h3>互动交流</h3>
            <p>评论点赞收藏，与同学交流学习心得</p>
          </div>
          <div class="feature-card">
            <div class="feature-card__icon">
              <el-icon><Medal /></el-icon>
            </div>
            <h3>优质资源</h3>
            <p>严格审核机制，确保资料质量</p>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import ResourceCard from '@/components/ResourceCard.vue'
import SkeletonCard from '@/components/SkeletonCard.vue'
import EmptyState from '@/components/EmptyState.vue'
import { getHotResources, getResourceList } from '@/api/resource'
import { getBannerList } from '@/api/banner'
import { coursesByGrade } from '@/utils/courseData'

const router = useRouter()

const hotResources = ref([])
const latestResources = ref([])
const hotLoading = ref(true)
const latestLoading = ref(true)
const loadFailed = ref(false)

// 轮播图优先走后端 /api/banner/list，后端不可用时回退本地占位图
const bannerFallback = [
  { imageUrl: '/images/banner/南湖主楼.png', link: '/resource' },
  { imageUrl: '/images/banner/秋天东大.jpg', link: '/resource' },
  { imageUrl: '/images/banner/红砖.jpg', link: '/upload' },
  { imageUrl: '/images/banner/火箭落日.jpg', link: '/resource' },
  { imageUrl: '/images/banner/冬天东大.jpg', link: '/resource' },
  { imageUrl: '/images/banner/秋天.jpg', link: '/resource' }
]
const banners = ref([...bannerFallback])

const normalizeImage = (url) => {
  if (!url) return ''
  try {
    const parsed = new URL(url, window.location.origin)
    // 只有本机后端返回的绝对地址需要转成相对路径走代理；
    // 外链图床保留完整 URL，否则 https://cdn.xxx.com/a.jpg 会被截成 /a.jpg 直接 404
    if (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1') {
      return parsed.pathname
    }
    return /^https?:\/\//i.test(url) ? url : parsed.pathname
  } catch (e) {
    return url
  }
}

const fetchBanners = async () => {
  try {
    const res = await getBannerList()
    const list = res?.data?.records || res?.data || []
    if (Array.isArray(list) && list.length) {
      banners.value = list.map(b => ({
        imageUrl: normalizeImage(b.imageUrl),
        link: b.linkUrl || b.link || '/resource'
      }))
    }
  } catch (e) {
    // 拉取失败时保留本地兜底，不报错打断页面
  }
}

const gradeSemesterOptions = [
  { key: '1-1', label: '大一上' },
  { key: '1-2', label: '大一下' },
  { key: '2-1', label: '大二上' },
  { key: '2-2', label: '大二下' },
  { key: '3-1', label: '大三上' },
  { key: '3-2', label: '大三下' },
  { key: '4-1', label: '大四上' },
  { key: '4-2', label: '大四下' }
]

const selectedOption = ref(null)

const currentLabel = computed(() => {
  const option = gradeSemesterOptions.find(o => o.key === selectedOption.value)
  return option ? option.label : ''
})

const currentCourses = computed(() => {
  if (!selectedOption.value) return []
  return coursesByGrade[selectedOption.value] || []
})

const selectOption = (key) => {
  selectedOption.value = selectedOption.value === key ? null : key
}

const goToCourseResources = (course) => {
  const query = { keyword: course.name }
  if (course.categoryId) {
    query.categoryId = course.categoryId
  }
  router.push({ path: '/resource', query })
}

const fetchHot = async () => {
  try {
    const res = await getHotResources(4)
    hotResources.value = (res.data || []).slice(0, 3)
  } catch (error) {
    console.error('Failed to fetch hot resources:', error)
    loadFailed.value = true
  } finally {
    hotLoading.value = false
  }
}

const fetchLatest = async () => {
  try {
    const res = await getResourceList({ pageNum: 1, pageSize: 4, status: 1 })
    latestResources.value = (res.data?.records || []).slice(0, 3)
  } catch (error) {
    console.error('Failed to fetch latest resources:', error)
    loadFailed.value = true
  } finally {
    latestLoading.value = false
  }
}

onMounted(() => {
  fetchBanners()
  fetchHot()
  fetchLatest()
})
</script>

<style scoped>
.home-page {
  min-height: 100%;
}

/* Hero */
.hero {
  position: relative;
  overflow: hidden;
  border-bottom: 1px solid rgba(255, 255, 255, 0.6);
  background: #0f1730;
}

.hero-carousel :deep(.el-carousel__container) {
  height: clamp(420px, 44vw, 520px);
}

.hero-slide {
  width: 100%;
  height: 100%;
  background-size: cover;
  background-position: center;
  background-repeat: no-repeat;
  cursor: pointer;
  transform: scale(1.02);
}

.hero-scrim {
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
  background:
    linear-gradient(100deg, rgba(9, 15, 38, 0.88) 0%, rgba(13, 21, 50, 0.66) 38%, rgba(16, 26, 60, 0.22) 68%, rgba(16, 26, 60, 0) 100%),
    linear-gradient(180deg, rgba(9, 15, 38, 0.25) 0%, transparent 30%, transparent 70%, rgba(244, 246, 253, 0.9) 100%);
}

.hero-overlay {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  pointer-events: none;
}

.hero-content {
  pointer-events: auto;
  max-width: 560px;
  padding-bottom: var(--space-6);
}

.hero-badge {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 5px var(--space-3);
  background: rgba(255, 255, 255, 0.14);
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: var(--radius-full);
  font-size: var(--text-xs);
  font-weight: var(--font-semibold);
  letter-spacing: 0.08em;
  color: rgba(255, 255, 255, 0.92);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  margin-bottom: var(--space-5);
}

.hero-title {
  font-size: clamp(32px, 4vw, 52px);
  font-weight: var(--font-bold);
  color: #ffffff;
  line-height: 1.15;
  letter-spacing: -0.03em;
  margin-bottom: var(--space-4);
}

.hero-title__accent {
  display: inline-block;
  background: linear-gradient(115deg, #c9d5ff 0%, #8fb8ff 45%, #79e8ee 100%);
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
}

.hero-subtitle {
  font-size: var(--text-base);
  color: rgba(255, 255, 255, 0.78);
  line-height: var(--leading-relaxed);
  margin-bottom: var(--space-6);
}

.hero-actions {
  display: flex;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.hero-actions :deep(.el-button--primary) {
  background: #ffffff;
  color: var(--accent-dim);
  box-shadow: 0 10px 28px rgba(4, 10, 30, 0.32);
}

.hero-actions :deep(.el-button--primary:hover) {
  background: #ffffff;
  color: var(--accent-dim);
  transform: translateY(-2px);
  filter: none;
}

.hero-btn-ghost {
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.42);
  color: #ffffff;
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}

.hero-btn-ghost:hover {
  background: rgba(255, 255, 255, 0.22);
  border-color: rgba(255, 255, 255, 0.75);
  color: #ffffff;
  transform: translateY(-2px);
}

.hero-carousel :deep(.el-carousel__indicator) {
  padding: var(--space-2) var(--space-1);
}

.hero-carousel :deep(.el-carousel__indicator .el-carousel__button) {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.55);
  opacity: 1;
}

.hero-carousel :deep(.el-carousel__indicator.is-active .el-carousel__button) {
  width: 24px;
  border-radius: var(--radius-full);
  background: #ffffff;
}

.hero-carousel :deep(.el-carousel__arrow) {
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(255, 255, 255, 0.4);
  color: #ffffff;
  width: 38px;
  height: 38px;
  backdrop-filter: blur(8px);
}

.hero-carousel :deep(.el-carousel__arrow:hover) {
  background: rgba(255, 255, 255, 0.3);
}

/* Sections */
.section {
  padding: var(--section-gap-lg) 0;
}

.section + .section {
  padding-top: 0;
}

.section-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  margin-bottom: var(--space-6);
  gap: var(--space-4);
  flex-wrap: wrap;
}

.section-header--centered {
  justify-content: center;
  text-align: center;
}

.section-title {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.section-badge {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  padding: 4px var(--space-3);
  background: rgba(74, 107, 255, 0.1);
  color: var(--accent);
  font-size: var(--text-xs);
  font-weight: var(--font-semibold);
  letter-spacing: 0.06em;
  border-radius: var(--radius-full);
}

.section-header--centered .section-badge {
  align-self: center;
}

.section-header h2 {
  font-size: var(--heading-2);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
  margin: 0;
  letter-spacing: -0.02em;
}

.section-desc {
  font-size: var(--text-sm);
  color: var(--text-secondary);
  margin: 0;
}

.view-more {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  transition: var(--transition-fast);
}

.view-more:hover {
  color: var(--accent);
  background: var(--bg-hover);
}

/* Course filter */
.filter-container {
  background: var(--glass-bg-strong);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border-radius: var(--radius-xl);
  padding: var(--space-6);
  border: 1px solid rgba(255, 255, 255, 0.8);
  box-shadow: var(--glass-shadow), var(--glass-highlight);
}

.grade-grid {
  display: grid;
  grid-template-columns: repeat(8, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-5);
}

.grade-btn {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-4) var(--space-2);
  border-radius: var(--radius);
  border: 1px solid var(--border-default);
  background: rgba(255, 255, 255, 0.75);
  color: var(--text-secondary);
  font-family: inherit;
  cursor: pointer;
  transition: transform var(--transition-fast), border-color var(--transition-fast),
    background var(--transition-fast), color var(--transition-fast), box-shadow var(--transition-fast);
}

.grade-btn:hover {
  border-color: rgba(74, 107, 255, 0.35);
  background: #fff;
  color: var(--text-primary);
  transform: translateY(-2px);
  box-shadow: 0 8px 20px rgba(41, 58, 130, 0.08);
}

.grade-btn--active {
  border-color: transparent;
  background: var(--gradient-brand);
  color: #fff;
  box-shadow: 0 10px 24px rgba(74, 107, 255, 0.3);
}

.grade-btn--active:hover {
  color: #fff;
  transform: translateY(-2px);
}

.grade-btn__icon {
  font-size: var(--text-xl);
}

.grade-btn__label {
  font-size: var(--text-sm);
  font-weight: var(--font-semibold);
}

.courses-panel {
  background: rgba(244, 247, 255, 0.8);
  border-radius: var(--radius-lg);
  padding: var(--space-5);
  border: 1px solid var(--border-subtle);
}

.courses-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--border-default);
}

.courses-header-left {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
}

.courses-header-icon {
  color: var(--accent);
}

.courses-title {
  font-size: var(--text-sm);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
}

.courses-count {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  white-space: nowrap;
}

.courses-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: var(--space-2);
}

.course-card {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-3) var(--space-4);
  background: rgba(255, 255, 255, 0.85);
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: transform var(--transition-fast), border-color var(--transition-fast), box-shadow var(--transition-fast);
}

.course-card:hover {
  border-color: rgba(74, 107, 255, 0.32);
  transform: translateX(2px);
  box-shadow: 0 6px 18px rgba(41, 58, 130, 0.07);
}

.course-card__icon {
  color: var(--text-muted);
  font-size: var(--text-lg);
  flex-shrink: 0;
}

.course-card__content {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  min-width: 0;
}

.course-card__name {
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-weight: var(--font-medium);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.course-card__hint {
  font-size: var(--text-xs);
  color: var(--text-muted);
}

.course-card__arrow {
  color: var(--text-muted);
  font-size: var(--text-xs);
  flex-shrink: 0;
}

/* Features */
.features-section {
  position: relative;
  background: rgba(255, 255, 255, 0.5);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border-top: 1px solid rgba(255, 255, 255, 0.7);
  padding: var(--section-gap-lg) 0;
}

.features-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-5);
}

.feature-card {
  padding: var(--space-7) var(--space-5);
  border-radius: var(--radius-lg);
  background: rgba(255, 255, 255, 0.8);
  border: 1px solid rgba(255, 255, 255, 0.9);
  box-shadow: var(--shadow-sm);
  transition: transform var(--transition), box-shadow var(--transition), border-color var(--transition);
}

.feature-card:hover {
  transform: translateY(-4px);
  border-color: rgba(74, 107, 255, 0.24);
  box-shadow: 0 16px 36px rgba(41, 58, 130, 0.1);
}

.feature-card__icon {
  width: 48px;
  height: 48px;
  border-radius: var(--radius);
  background: var(--gradient-brand-soft);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--accent);
  font-size: var(--text-xl);
  margin-bottom: var(--space-4);
  box-shadow: inset 0 0 0 1px rgba(74, 107, 255, 0.12);
}

.feature-card h3 {
  font-size: var(--heading-3);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
  margin: 0 0 var(--space-2);
}

.feature-card p {
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
  margin: 0;
}

/* Transition */
.slide-fade-enter-active { transition: opacity 0.2s ease-out, transform 0.2s ease-out; }
.slide-fade-leave-active { transition: opacity 0.15s ease-in; }
.slide-fade-enter-from { transform: translateY(8px); opacity: 0; }
.slide-fade-leave-to { opacity: 0; }

@media (max-width: 1279px) {
  .grade-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .features-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 767px) {
  .hero-carousel :deep(.el-carousel__container) {
    height: 400px;
  }

  .hero-scrim {
    background:
      linear-gradient(180deg, rgba(9, 15, 38, 0.5) 0%, rgba(9, 15, 38, 0.72) 55%, rgba(9, 15, 38, 0.9) 100%),
      linear-gradient(180deg, transparent 60%, rgba(244, 246, 253, 0.85) 100%);
  }

  .hero-overlay {
    align-items: flex-end;
  }

  .hero-overlay .container {
    padding-bottom: var(--space-6);
  }

  .hero-content {
    padding-bottom: 0;
  }

  .hero-title {
    font-size: var(--text-3xl);
  }

  .hero-subtitle {
    font-size: var(--text-sm);
    margin-bottom: var(--space-4);
  }

  .section {
    padding: var(--section-gap-md) 0;
  }

  .section + .section {
    padding-top: 0;
  }

  .grade-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .filter-container {
    padding: var(--space-4);
  }

  .features-section {
    padding: var(--section-gap-md) 0;
  }

  .features-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .feature-card {
    padding: var(--space-5);
  }
}
</style>
