<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, errorMessage, type Result } from '../api/auth'
import { useAuth } from '../stores/auth'

interface Task {
  task_id: string
  topic: string
  status: string
  updated_at: string
}
const statuses: Record<string, string> = {
  CREATED: '已创建', RUNNING: '执行中', HUMAN_REVIEW: '人工审核', PENDING_REVIEW: '待复核',
  DELIVERED: '已交付', FAILED: '执行失败', TERMINATED: '已终止',
}
const store = useAuth()
const rows = ref<Task[]>([])
const total = ref(0)
const page = ref(1)
const busy = ref(true)
const error = ref('')
const dev = import.meta.env.DEV

async function load(next: number) {
  busy.value = true
  error.value = ''
  try {
    const { data } = await api.get<Result<{ items: Task[], total: number }>>('/tasks', {
      params: { page: next, page_size: 10 },
    })
    rows.value = data.data.items
    total.value = data.data.total
    page.value = next
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
onMounted(() => load(1))
</script>

<template>
  <section class="sheet tasks">
    <div class="eyebrow">NEWSROOM</div>
    <h1>{{ store.user?.role === 'admin' ? '全部任务' : '我的任务' }}</h1>
    <p class="muted">共 {{ total }} 个采编任务</p>
    <p v-if="busy" role="status">正在加载任务…</p>
    <div v-else-if="error"><p role="alert">{{ error }}</p><button @click="load(page)">重试</button></div>
    <p v-else-if="!rows.length" class="empty">暂无采编任务</p>
    <ul v-else>
      <li v-for="task in rows" :key="task.task_id">
        <div>{{ task.topic }}<small>{{ new Date(task.updated_at).toLocaleString('zh-CN') }}</small></div>
        <span>{{ statuses[task.status] || task.status }}</span>
      </li>
    </ul>
    <nav v-if="total > 10">
      <button :disabled="busy || page === 1" @click="load(page - 1)">上一页</button>
      {{ page }} / {{ Math.ceil(total / 10) }}
      <button :disabled="busy || page * 10 >= total" @click="load(page + 1)">下一页</button>
    </nav>
    <div v-if="dev" class="foot">
      <a href="/demo" target="_blank" rel="noopener">打开工作流联调台 ↗</a>
      <small>联调台使用临时数据，演示任务不会保存到此列表。</small>
    </div>
  </section>
</template>
