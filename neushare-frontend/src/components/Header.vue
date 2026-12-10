<template>
  <header :class="['header', { 'header--scrolled': scrolled }]">
    <div class="header-container">
      <div class="logo" @click="router.push('/')">
        <div class="logo-mark">
          <el-icon :size="18"><Reading /></el-icon>
        </div>
        <span class="logo-text">NeuShare</span>
      </div>

      <nav class="nav-menu">
        <router-link to="/" class="nav-item">首页</router-link>
        <router-link to="/resource" class="nav-item">资源广场</router-link>
        <router-link to="/community" class="nav-item">社区</router-link>
        <router-link to="/postgrad-guide" class="nav-item">考研指南</router-link>
        <router-link v-if="userStore.isLoggedIn" to="/upload" class="nav-item">上传资料</router-link>
        <router-link v-if="userStore.isLoggedIn" to="/ai" class="nav-item">AI助手</router-link>
      </nav>

      <div class="header-right">
        <template v-if="userStore.isLoggedIn">
          <el-dropdown trigger="click" @command="handleCommand" popper-class="header-dropdown">
            <span class="user-info">
              <el-avatar :size="32" :src="userStore.userInfo?.avatarUrl" class="user-avatar">
                {{ getInitial(userStore.userInfo?.nickname || userStore.username) }}
              </el-avatar>
              <span class="username">{{ userStore.userInfo?.nickname || userStore.username }}</span>
              <el-icon class="arrow-icon"><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile"><el-icon><User /></el-icon>个人中心</el-dropdown-item>
                <el-dropdown-item command="resources"><el-icon><Document /></el-icon>我的资料</el-dropdown-item>
                <el-dropdown-item command="favorites"><el-icon><Star /></el-icon>我的收藏</el-dropdown-item>
                <el-dropdown-item v-if="userStore.isAdmin" command="admin" divided><el-icon><Setting /></el-icon>管理后台</el-dropdown-item>
                <el-dropdown-item command="logout" divided><el-icon><SwitchButton /></el-icon>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
        <template v-else>
          <el-button class="btn-login" @click="router.push('/login')">登录</el-button>
          <el-button class="btn-register" type="primary" @click="router.push('/register')">注册</el-button>
        </template>

        <button class="menu-toggle" type="button" aria-label="打开菜单" @click="menuVisible = true">
          <el-icon :size="20"><Menu /></el-icon>
        </button>
      </div>
    </div>

    <el-drawer
      v-model="menuVisible"
      direction="rtl"
      size="280px"
      :with-header="false"
    >
      <div class="drawer-head">
        <div class="logo-mark">
          <el-icon :size="18"><Reading /></el-icon>
        </div>
        <span class="logo-text">NeuShare</span>
      </div>

      <nav class="drawer-nav">
        <router-link to="/" class="drawer-item">首页</router-link>
        <router-link to="/resource" class="drawer-item">资源广场</router-link>
        <router-link to="/community" class="drawer-item">社区</router-link>
        <router-link to="/postgrad-guide" class="drawer-item">考研指南</router-link>
        <router-link v-if="userStore.isLoggedIn" to="/upload" class="drawer-item">上传资料</router-link>
        <router-link v-if="userStore.isLoggedIn" to="/ai" class="drawer-item">AI助手</router-link>
        <template v-if="userStore.isLoggedIn">
          <router-link to="/profile/info" class="drawer-item">个人中心</router-link>
          <router-link to="/profile/resources" class="drawer-item">我的资料</router-link>
          <router-link to="/profile/favorites" class="drawer-item">我的收藏</router-link>
          <router-link v-if="userStore.isAdmin" to="/admin/dashboard" class="drawer-item">管理后台</router-link>
        </template>
      </nav>

      <div class="drawer-actions">
        <template v-if="userStore.isLoggedIn">
          <el-button class="drawer-btn" @click="handleCommand('logout')">退出登录</el-button>
        </template>
        <template v-else>
          <el-button class="drawer-btn" @click="go('/login')">登录</el-button>
          <el-button class="drawer-btn" type="primary" @click="go('/register')">注册</el-button>
        </template>
      </div>
    </el-drawer>
  </header>
</template>

<script setup>
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/store/modules/user'
import { ElMessageBox } from 'element-plus'
import { getInitial } from '@/utils/format'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const menuVisible = ref(false)

// 顶栏滚过首屏后加深毛玻璃和描边，避免和内容糊在一起
const scrolled = ref(false)
const onScroll = () => {
  scrolled.value = window.scrollY > 8
}

onMounted(() => {
  onScroll()
  window.addEventListener('scroll', onScroll, { passive: true })
})

onUnmounted(() => {
  window.removeEventListener('scroll', onScroll)
})

watch(() => route.fullPath, () => {
  menuVisible.value = false
})

const go = (path) => {
  menuVisible.value = false
  router.push(path)
}

const handleCommand = (command) => {
  menuVisible.value = false
  switch (command) {
    case 'profile': router.push('/profile/info'); break
    case 'resources': router.push('/profile/resources'); break
    case 'favorites': router.push('/profile/favorites'); break
    case 'admin': router.push('/admin/dashboard'); break
    case 'logout':
      ElMessageBox.confirm('确定要退出登录吗？', '提示', {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        type: 'warning'
      }).then(() => { userStore.logout() }).catch(() => {})
      break
  }
}
</script>

<style scoped>
.header {
  position: sticky;
  top: 0;
  z-index: var(--z-sticky);
  height: var(--header-height);
  background: rgba(255, 255, 255, 0.6);
  backdrop-filter: saturate(180%) blur(18px);
  -webkit-backdrop-filter: saturate(180%) blur(18px);
  border-bottom: 1px solid rgba(255, 255, 255, 0.5);
  transition: background var(--transition), box-shadow var(--transition), border-color var(--transition);
}

.header--scrolled {
  background: rgba(255, 255, 255, 0.82);
  border-bottom-color: var(--border-default);
  box-shadow: 0 8px 30px rgba(41, 58, 130, 0.07);
}

.header-container {
  max-width: var(--container-max);
  margin: 0 auto;
  padding: 0 var(--space-6);
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-6);
}

.logo {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  cursor: pointer;
  user-select: none;
  flex-shrink: 0;
}

.logo-mark {
  width: 34px;
  height: 34px;
  border-radius: 11px;
  background: var(--gradient-brand);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-inverse);
  flex-shrink: 0;
  box-shadow: 0 6px 16px rgba(74, 107, 255, 0.32);
}

.logo-text {
  font-size: var(--text-lg);
  font-weight: var(--font-bold);
  color: var(--text-primary);
  letter-spacing: -0.03em;
}

.nav-menu {
  display: flex;
  gap: var(--space-1);
  flex: 1;
  justify-content: center;
}

.nav-item {
  color: var(--text-secondary);
  text-decoration: none;
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  padding: var(--space-2) var(--space-4);
  border-radius: var(--radius-full);
  transition: var(--transition-fast);
  white-space: nowrap;
}

.nav-item:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.9);
}

.nav-item.router-link-active {
  color: var(--accent);
  background: rgba(74, 107, 255, 0.1);
  font-weight: var(--font-semibold);
  box-shadow: inset 0 0 0 1px rgba(74, 107, 255, 0.14);
}

.header-right {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.btn-login {
  background: transparent;
  border-color: var(--border-strong);
  color: var(--text-primary);
}

.btn-login:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.user-info {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  cursor: pointer;
  padding: var(--space-1) var(--space-2);
  border-radius: var(--radius-sm);
  transition: var(--transition-fast);
}

.user-info:hover {
  background: var(--bg-hover);
}

.user-avatar {
  background: var(--gradient-brand-soft);
  color: var(--accent);
  font-weight: var(--font-semibold);
  font-size: var(--text-sm);
  box-shadow: inset 0 0 0 1px rgba(74, 107, 255, 0.16);
}

.username {
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  color: var(--text-primary);
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.arrow-icon {
  color: var(--text-muted);
  font-size: var(--text-xs);
}

.menu-toggle {
  display: none;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-primary);
  cursor: pointer;
}

.menu-toggle:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

/* Drawer */
.drawer-head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--border-subtle);
}

.drawer-nav {
  display: flex;
  flex-direction: column;
  padding: var(--space-3) 0;
}

.drawer-item {
  padding: var(--space-3);
  color: var(--text-secondary);
  font-size: var(--text-base);
  font-weight: var(--font-medium);
  border-radius: var(--radius-sm);
}

.drawer-item:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.85);
}

.drawer-item.router-link-active {
  color: var(--accent);
  background: rgba(74, 107, 255, 0.1);
  font-weight: var(--font-semibold);
}

.drawer-actions {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px solid var(--border-subtle);
}

.drawer-btn {
  width: 100%;
  margin-left: 0;
}

@media (max-width: 767px) {
  .header-container {
    padding: 0 var(--space-4);
  }

  .nav-menu {
    display: none;
  }

  .menu-toggle {
    display: flex;
  }

  .username {
    display: none;
  }
}
</style>
