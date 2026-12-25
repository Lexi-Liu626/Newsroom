<script setup lang="ts">
import { ref } from 'vue'
import { auth, errorMessage } from './api/auth'
import { useAuth } from './stores/auth'
import { router } from './router'

const store = useAuth()
const busy = ref(false)
const error = ref('')

async function logout() {
  busy.value = true
  try {
    await auth.logout()
    store.clear()
    error.value = ''
    await router.replace('/login')
  } catch (e) {
    if (store.user) error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <header>
    <RouterLink class="brand" to="/">
      <span class="mark">AI</span>
      <span><strong>AI Newsroom</strong><small>多智能体新闻编辑部</small></span>
    </RouterLink>
    <nav v-if="store.user">
      <span class="user">{{ store.user.display_name }}</span>
      <RouterLink to="/change-password">修改密码</RouterLink>
      <button class="quiet" :disabled="busy" @click="logout">退出登录</button>
    </nav>
  </header>
  <p v-if="error && store.user" role="alert">{{ error }}</p>
  <main>
    <RouterView :key="$route.path" />
  </main>
</template>
