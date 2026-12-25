<script setup lang="ts">
import { ref } from 'vue'
import { useRoute } from 'vue-router'
import { auth, errorMessage } from '../api/auth'
import { useAuth } from '../stores/auth'
import { destination, expire, router } from '../router'
import PasswordField from '../components/PasswordField.vue'

const route = useRoute()
const store = useAuth()
const register = route.name === 'register'
const changing = route.name === 'password'
const title = changing ? '修改密码' : register ? '创建账号' : '登录编辑部'
const caption = changing ? '修改后，所有设备都需要重新登录。' :
  register ? '注册后即可使用你的个人采编工作区。' : '登录后继续采编、审阅和导出稿件。'
const notice = store.notice
store.notice = ''
const username = ref('')
const displayName = ref('')
const oldPassword = ref('')
const password = ref('')
const confirm = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value) return
  error.value = ''
  if ((changing || register) && !password.value.trim()) {
    error.value = '密码不能全为空格'
    return
  }
  if ((changing || register) && password.value !== confirm.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  if (register && !displayName.value) {
    error.value = '请输入显示名称'
    return
  }
  busy.value = true
  try {
    if (changing) {
      await auth.changePassword(oldPassword.value, password.value)
      store.clear()
      store.notice = '密码已修改，请使用新密码登录'
      await router.replace('/login')
    } else if (register) {
      await auth.register(username.value, displayName.value, password.value)
      store.notice = '注册成功，请登录'
      await router.replace({ name: 'login', query: route.query })
    } else {
      const result = await auth.login(username.value, password.value)
      store.start(result.data.data, expire)
      await router.replace(destination(route.query.next))
    }
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="sheet" aria-labelledby="title">
    <div class="eyebrow">NEWSROOM</div>
    <h1 id="title">{{ title }}</h1>
    <p class="muted">{{ caption }}</p>
    <form @submit.prevent="submit">
      <label v-if="!changing">用户名
        <input v-model.trim="username" autocomplete="username" required
          placeholder="请输入用户名" maxlength="64" pattern="[a-zA-Z0-9_.\x2d]{3,64}"
          title="3 至 64 个英文字母、数字、点、下划线或短横线">
        <small v-if="register">3 至 64 位，支持英文字母、数字、点、下划线和短横线</small>
      </label>
      <label v-if="register">显示名称
        <input v-model.trim="displayName" required maxlength="64" placeholder="你在编辑部使用的名字">
      </label>
      <PasswordField v-if="changing" v-model="oldPassword" label="原密码" current />
      <PasswordField v-model="password" :label="changing ? '新密码' : '密码'" :current="!register && !changing" />
      <PasswordField v-if="register || changing" v-model="confirm" label="确认密码" />
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="notice" role="status">{{ notice }}</p>
      <button class="primary" :disabled="busy">{{ busy ? '处理中…' : changing ? '保存新密码' : register ? '注册' : '登录' }}</button>
    </form>
    <div class="foot">
      <RouterLink v-if="changing" to="/tasks">返回任务列表</RouterLink>
      <template v-else>
        {{ register ? '已有账号？' : '还没有账号？' }}
        <RouterLink :to="{ name: register ? 'login' : 'register', query: route.query }">
          {{ register ? '返回登录' : '注册账号' }}
        </RouterLink>
      </template>
    </div>
  </section>
</template>
