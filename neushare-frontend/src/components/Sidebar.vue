<template>
  <aside class="sidebar">
    <el-menu
      :default-active="activeMenu"
      class="sidebar-menu"
      @select="handleSelect"
    >
      <el-menu-item index="/profile/info">
        <el-icon><User /></el-icon>
        <span>个人资料</span>
      </el-menu-item>
      <el-menu-item index="/profile/resources">
        <el-icon><Document /></el-icon>
        <span>我的资料</span>
      </el-menu-item>
      <el-menu-item index="/profile/favorites">
        <el-icon><Star /></el-icon>
        <span>我的收藏</span>
      </el-menu-item>
      <el-menu-item index="/profile/ai">
        <el-icon><MagicStick /></el-icon>
        <span>AI 助手设置</span>
      </el-menu-item>
    </el-menu>
  </aside>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

const activeMenu = computed(() => route.path)

const handleSelect = (index) => {
  router.push(index)
}
</script>

<style scoped>
.sidebar {
  width: 208px;
  background: var(--glass-bg-strong);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border-radius: var(--radius-lg);
  border: 1px solid rgba(255, 255, 255, 0.8);
  overflow: hidden;
  flex-shrink: 0;
  align-self: flex-start;
  box-shadow: var(--glass-shadow), var(--glass-highlight);
}

.sidebar-menu {
  border-right: none;
  background: transparent;
  padding: var(--space-2);
}

.sidebar-menu .el-menu-item {
  height: var(--control-height-lg);
  line-height: var(--control-height-lg);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  border-radius: var(--radius-sm);
  margin-bottom: var(--space-1);
  transition: var(--transition-fast);
}

.sidebar-menu .el-menu-item:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.9);
}

.sidebar-menu .el-menu-item.is-active {
  background: rgba(74, 107, 255, 0.1);
  color: var(--accent);
  font-weight: var(--font-semibold);
  box-shadow: inset 0 0 0 1px rgba(74, 107, 255, 0.14);
}

@media (max-width: 767px) {
  .sidebar {
    width: 100%;
  }

  .sidebar-menu {
    display: flex;
    padding: var(--space-2);
    overflow-x: auto;
  }

  .sidebar-menu .el-menu-item {
    flex: 1;
    justify-content: center;
    height: var(--control-height-lg);
    line-height: var(--control-height-lg);
    margin-bottom: 0;
    padding: 0 var(--space-2) !important;
    white-space: nowrap;
  }
}
</style>
