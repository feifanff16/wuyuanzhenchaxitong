<template>
  <div class="login-page">
    <el-card class="login-card" shadow="always">
      <h2>无源侦察数据分析系统</h2>
      <el-form ref="formRef" :model="form" :rules="rules" @submit.prevent="doLogin">
        <el-form-item prop="username">
          <label class="sr-only" for="login-username">用户名</label>
          <el-input id="login-username" v-model="form.username" placeholder="用户名" :prefix-icon="User" />
        </el-form-item>
        <el-form-item prop="password">
          <label class="sr-only" for="login-password">密码</label>
          <el-input id="login-password" v-model="form.password" type="password" placeholder="密码" :prefix-icon="Lock" show-password @keyup.enter="doLogin" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" native-type="submit" style="width:100%">
            登 录
          </el-button>
        </el-form-item>
        <div class="forgot-row">
          <a class="forgot-link" @click="forgotVisible = true">忘记密码？</a>
        </div>
      </el-form>
    </el-card>

    <!-- 忘记密码弹窗 -->
    <el-dialog v-model="forgotVisible" title="忘记密码" width="420px" :close-on-click-modal="false">
      <el-alert type="info" :closable="false" show-icon style="margin-bottom:16px">
        <div>本系统为内网部署的企业系统，不支持在线自助找回密码。</div>
      </el-alert>
      <div style="padding:12px 0;line-height:1.8;color:#334155">
        <p>请联系<strong>系统管理员</strong>为您重置密码：</p>
        <el-descriptions :column="1" border style="margin-top:12px">
          <el-descriptions-item label="管理员账号">admin</el-descriptions-item>
          <el-descriptions-item label="重置路径">系统管理 → 用户管理 → 选中用户 → 重置密码</el-descriptions-item>
        </el-descriptions>
      </div>
      <template #footer>
        <el-button type="primary" @click="forgotVisible = false">知道了</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { Lock, User } from '@element-plus/icons-vue'

const store = useAppStore()
const router = useRouter()
const loading = ref(false)
const formRef = ref<FormInstance>()

const form = reactive({ username: '', password: '' })
const forgotVisible = ref(false)

const rules: FormRules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
  ],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, message: '密码长度至少 6 位', trigger: 'blur' },
  ],
}

async function doLogin() {
  // 手动触发表单校验
  if (!formRef.value) return
  try {
    await formRef.value.validate()
  } catch {
    // 校验失败，Element Plus 会自动显示各字段的 inline 错误
    return
  }

  loading.value = true
  try {
    await store.login(form.username, form.password)
    router.push('/dashboard')
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '登录失败，请检查用户名和密码')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page { display:flex;align-items:center;justify-content:center;height:100vh;background:linear-gradient(135deg,#1E40AF,#3B82F6); }
.login-card { width:400px; }
.login-card h2 { text-align:center;margin-bottom:24px;color:#0F172A; }
.forgot-row { text-align:right; margin-top:-8px; }
.forgot-link { color:#2563EB; cursor:pointer; font-size:13px; }
.forgot-link:hover { text-decoration:underline; }
.sr-only { position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0; }
</style>
