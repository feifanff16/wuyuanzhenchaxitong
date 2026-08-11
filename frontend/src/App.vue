<template>
  <router-view />
</template>

<script setup lang="ts">
import { useAppStore } from '@/stores/app'
import { onMounted } from 'vue'

const store = useAppStore()

onMounted(async () => {
  // 尝试恢复用户状态（Cookie 自动携带），失败则由路由守卫处理
  try {
    await store.fetchUser()
  } catch {
    // 未登录，路由守卫会重定向到 /login
  }
})
</script>
