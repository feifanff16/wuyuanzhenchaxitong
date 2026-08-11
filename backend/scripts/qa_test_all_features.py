"""第三方测试员视角 — 全功能点 HTTP 实测。

模拟真实测评公司人员，按前端页面顺序逐个点击每个按钮/功能点，记录每个的：
- HTTP 状态码是否符合预期
- 响应内容是否合理
- 边界/异常输入是否被正确处理

输出格式：每个功能点一行 [PASS/FAIL/WARN] 描述。
"""
import urllib.request, urllib.error, json, http.cookiejar, time, io, sys

from app.utils.digests import md5_bytes

# 强制无缓冲输出
sys.stdout.reconfigure(line_buffering=True)

BASE = 'http://127.0.0.1:8769'
results = []

def record(category, name, status, expected, actual, note=''):
    tag = 'PASS' if (isinstance(expected, (tuple,set,list)) and actual in expected) or actual == expected else 'FAIL'
    if expected == 'ANY_OK' and 200 <= actual < 500:
        tag = 'PASS'
    if expected == 'SUCCESS' and 200 <= actual < 300:
        tag = 'PASS'
    if expected == 'NO_CRASH' and actual < 500:
        tag = 'PASS'
    results.append((category, name, tag, expected, actual, note))

class Sess:
    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
    def call(self, method, path, body=None, headers=None, raw_body=None, params=None):
        # query 参数拼到 URL
        if params:
            from urllib.parse import urlencode
            sep = '&' if '?' in path else '?'
            path = f'{path}{sep}{urlencode(params)}'
        if raw_body is not None:
            data = raw_body
        else:
            data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f'{BASE}{path}', data=data, method=method)
        # 默认 JSON content-type，除非 headers 显式指定
        ct = 'application/json'
        if data is not None:
            if headers and 'Content-Type' in headers:
                ct = headers['Content-Type']
            req.add_header('Content-Type', ct)
        if headers:
            for k,v in headers.items():
                if k == 'Content-Type': continue
                if not isinstance(v, (str, bytes)): continue
                req.add_header(k, v)
        try:
            r = self.opener.open(req)
            return r.status, r.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', errors='replace')


# 准备账号（带重试，规避限流累积）
def login_with_retry(sess, username, password, retries=8):
    for i in range(retries):
        code, _ = sess.call('POST','/api/auth/login',{'username':username,'password':password})
        if code == 200:
            return True
        if code == 429:
            time.sleep(8)
        else:
            return False
    return False

admin = Sess(); op = Sess()
login_with_retry(admin, 'admin', 'Admin@2026')
login_with_retry(op, 'operator', 'Operator@2026')

print('=' * 70)
print('功能区 1: 登录与认证')
print('=' * 70)

# 1.1 正常登录
code, body = admin.call('POST','/api/auth/login',{'username':'admin','password':'Admin@2026'})
record('认证','1.1 正确账号登录', code, 200, code, body[:80])
# 1.2 错误密码
code, _ = Sess().call('POST','/api/auth/login',{'username':'admin','password':'WRONG'})
record('认证','1.2 密码错误返回401', code, 401, code)
# 1.3 不存在的用户
code, _ = Sess().call('POST','/api/auth/login',{'username':'ghost','password':'x'})
record('认证','1.3 不存在用户返回401', code, 401, code)
# 1.4 空用户名
code, _ = Sess().call('POST','/api/auth/login',{'username':'','password':'x'})
record('认证','1.4 空用户名应422', code, 422, code)
# 1.5 缺字段
code, _ = Sess().call('POST','/api/auth/login',{'username':'admin'})
record('认证','1.5 缺密码字段应422', code, 422, code)
# 1.6 /auth/me
code, body = admin.call('GET','/api/auth/me')
record('认证','1.6 获取当前用户信息', code, 200, code)
# 1.7 未登录访问 /auth/me
code, _ = Sess().call('GET','/api/auth/me')
record('认证','1.7 未登录访问me应401', code, 401, code)
# 1.8 登出
logout_sess = Sess()
logout_sess.call('POST','/api/auth/login',{'username':'admin','password':'Admin@2026'})
code, _ = logout_sess.call('POST','/api/auth/logout')
record('认证','1.8 登出', code, 200, code)
# 1.9 登出后旧 token 失效
code, _ = logout_sess.call('GET','/api/auth/me')
record('认证','1.9 登出后再访问应401', code, 401, code)
# 1.10 refresh
code, body = admin.call('POST','/api/auth/refresh')
record('认证','1.10 刷新token', code, 200, code, body[:80])

print('\n' + '=' * 70)
print('功能区 2: 任务管理（创建/列表/详情/更新/删除）')
print('=' * 70)

# 2.1 创建任务
code, body = op.call('POST','/api/tasks',{'task_name':'QA测试任务A'})
record('任务','2.1 创建任务', code, 201, code)
tid_a = json.loads(body)['task_id'] if code == 201 else 'TASK_A'
# 2.2 创建任务带完整字段
code, body = op.call('POST','/api/tasks',{'task_name':'QA完整字段','data_source':'雷达A','task_area':'区域1','description':'描述'})
record('任务','2.2 创建带完整字段', code, 201, code)
# 2.3 任务名超长（Bug#2 修复后应 422）
code, _ = op.call('POST','/api/tasks',{'task_name':'X'*5000})
record('任务','2.3 超长task_name应422', code, 422, code)
# 2.4 任务列表
code, body = op.call('GET','/api/tasks')
record('任务','2.4 任务列表', code, 200, code)
# 2.5 任务列表分页参数
code, body = op.call('GET','/api/tasks?page=1&page_size=5')
record('任务','2.5 分页查询', code, 200, code)
# 2.6 任务列表状态过滤
code, body = op.call('GET','/api/tasks?status=created')
record('任务','2.6 状态过滤', code, 200, code)
# 2.7 任务列表关键字搜索
code, body = op.call('GET','/api/tasks?keyword=QA')
record('任务','2.7 关键字搜索', code, 200, code)
# 2.8 任务详情
code, body = op.call('GET',f'/api/tasks/{tid_a}')
record('任务','2.8 任务详情', code, 200, code)
# 2.9 不存在的任务
code, _ = op.call('GET','/api/tasks/TASK_NOT_EXIST')
record('任务','2.9 不存在任务详情应404/403', code, (404,403), code)
# 2.10 更新任务
code, body = op.call('PUT',f'/api/tasks/{tid_a}',{'task_name':'QA改名后'})
record('任务','2.10 更新任务', code, 200, code)
# 2.11 路径穿越 task_id
code, _ = op.call('GET','/api/tasks/..%2F..%2Fetc')
record('任务','2.11 task_id路径穿越应拒绝', code, (400,404,422), code)

print('\n' + '=' * 70)
print('功能区 3: 数据导入（分片上传 + 示例导入）')
print('=' * 70)

# 3.1 导入示例数据（Bug#1 修复后应能直接分析）
code, body = op.call('POST',f'/api/tasks/{tid_a}/quick-import-sample')
record('数据','3.1 导入示例数据', code, 200, code)
code, body = op.call('GET',f'/api/tasks/{tid_a}')
has_std = json.loads(body).get('has_standard_file') if code == 200 else None
record('数据','3.2 导入后has_standard_file=True', has_std, True, has_std, 'Bug#1 关键检查点')
# 3.3 数据预览
code, body = op.call('GET',f'/api/tasks/{tid_a}/data/preview')
record('数据','3.3 数据预览', code, 200, code)
# 3.4 数据统计
code, body = op.call('GET',f'/api/tasks/{tid_a}/data/statistics')
record('数据','3.4 数据统计', code, 200, code)
# 3.5 数据图表
code, body = op.call('GET',f'/api/tasks/{tid_a}/data/charts')
record('数据','3.5 数据图表', code, (200,400,404), code)
# 3.6 数据筛选
code, body = op.call('POST',f'/api/tasks/{tid_a}/data/filter',None,params={'rf_min':1000,'rf_max':2000})
record('数据','3.6 数据筛选', code, 'NO_CRASH', code)
# 3.7 取消筛选
code, body = op.call('DELETE',f'/api/tasks/{tid_a}/data/filter')
record('数据','3.7 取消筛选', code, 'NO_CRASH', code)
# 3.8 分片上传 - 初始化（非法类型）
code, _ = op.call('POST',f'/api/tasks/{tid_a}/upload/init',{'file_name':'bad.exe','file_size':100,'file_md5':'x'*32})
record('数据','3.8 非法文件类型应400', code, 400, code)
# 3.9 分片上传 - 超大文件
code, _ = op.call('POST',f'/api/tasks/{tid_a}/upload/init',{'file_name':'big.csv','file_size':3*1024*1024*1024,'file_md5':'x'*32})
record('数据','3.9 超2GB应413', code, 413, code)

# 3.10 完整分片上传流程（小CSV，multipart form 模拟前端 FormData）
csv_content = b"toa_s,rf_MHz,pw_us,pa_dBm,doa_deg\n0.001,1000,2.5,-30,45\n0.002,1100,3.0,-32,46\n"
md5 = md5_bytes(csv_content)
code, body = op.call('POST',f'/api/tasks/{tid_a}/upload/init',{'file_name':'small.csv','file_size':len(csv_content),'file_md5':md5})
record('数据','3.10 分片上传初始化', code, 201, code)
if code == 201:
    upload_id = json.loads(body)['upload_id']
    # multipart/form-data，file 字段（前端 FormData.append('file', ...)）
    boundary = '----QABoundary' + md5_bytes(b'qa')[:8]
    multipart_body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="chunk0"\r\n'
        f'Content-Type: application/octet-stream\r\n\r\n'
    ).encode() + csv_content + f'\r\n--{boundary}--\r\n'.encode()
    code, body = op.call('POST',f'/api/tasks/{tid_a}/upload/{upload_id}/chunk',None,
        {'Content-Type':f'multipart/form-data; boundary={boundary}'},
        raw_body=multipart_body, params={'index':0})
    record('数据','3.11 上传分片(multipart)', code, 200, code, body[:150])
    code, body = op.call('POST',f'/api/tasks/{tid_a}/upload/{upload_id}/complete')
    record('数据','3.12 完成上传', code, 200, code, body[:150])

print('\n' + '=' * 70)
print('功能区 4: 一键分析')
print('=' * 70)

# 4.1 查询可用算法
code, body = op.call('GET',f'/api/tasks/{tid_a}/analysis/algorithms')
record('分析','4.1 可用算法列表', code, 200, code)
# 4.2 启动分析（已导入示例数据）
code, body = op.call('POST',f'/api/tasks/{tid_a}/analysis/run',{})
record('分析','4.2 启动分析', code, 202, code)
# 4.3 查询分析状态
code, body = op.call('GET',f'/api/tasks/{tid_a}/analysis/status')
record('分析','4.3 查询分析状态', code, 200, code)
# 4.4 查询分析日志
code, body = op.call('GET',f'/api/tasks/{tid_a}/analysis/logs')
record('分析','4.4 查询分析日志', code, 200, code)
# 4.5 取消分析
code, body = op.call('POST',f'/api/tasks/{tid_a}/analysis/cancel')
record('分析','4.5 取消分析', code, 'NO_CRASH', code)

# 等待取消生效
for _ in range(15):
    time.sleep(1)
    _, status_body = op.call('GET',f'/api/tasks/{tid_a}/analysis/status')
    try:
        s = json.loads(status_body)
        if s.get('status') not in ('preprocessing','analyzing', None): break
    except Exception:
        break

print('\n' + '=' * 70)
print('功能区 5: 结果查看（分选/识别/目标匹配）')
print('=' * 70)

# 5.1 分选结果
code, body = op.call('GET',f'/api/tasks/{tid_a}/sorting-results')
record('结果','5.1 分选结果列表', code, 200, code)
# 5.2 识别结果
code, body = op.call('GET',f'/api/tasks/{tid_a}/recognition-results')
record('结果','5.2 识别结果列表', code, 200, code)
# 5.3 目标匹配
code, body = op.call('GET',f'/api/tasks/{tid_a}/target-matches')
record('结果','5.3 目标匹配', code, 200, code)
# 5.4 不存在的任务查结果
code, _ = op.call('GET','/api/tasks/TASK_GHOST/sorting-results')
record('结果','5.4 不存在任务查结果', code, (403,404), code)

print('\n' + '=' * 70)
print('功能区 6: 快报生成')
print('=' * 70)

# 6.1 报告模板
code, body = op.call('GET','/api/report-templates')
record('快报','6.1 报告模板', code, 200, code)
# 6.2 报告能力
code, body = op.call('GET','/api/report-capabilities')
record('快报','6.2 报告能力', code, 200, code)
# 6.3 任务历史报告
code, body = op.call('GET',f'/api/tasks/{tid_a}/reports')
record('快报','6.3 任务历史报告', code, 200, code)
# 6.4 报告预览
code, body = op.call('GET',f'/api/tasks/{tid_a}/reports/preview')
record('快报','6.4 报告预览', code, 'NO_CRASH', code)

print('\n' + '=' * 70)
print('功能区 7: 目标库')
print('=' * 70)

# 7.1 目标列表（普通用户可见）
code, body = op.call('GET','/api/emitters')
record('目标','7.1 普通用户-目标列表', code, 200, code)
# 7.2 普通用户创建目标 —— Bug#7：前端无 v-if 守卫，后端 require_admin，导致 UX 不一致
code, body = op.call('POST','/api/emitters',{'emitter_name':'QA目标','emitter_type':'radar'})
record('目标','7.2 普通用户-创建目标(Bug#7 应403)', code, 403, code,
       '前端TargetLibraryView对普通用户显示新增按钮，后端却 require_admin')
# 7.3 管理员创建目标（正常路径）
code, body = admin.call('POST','/api/emitters',{'emitter_name':'QA目标','emitter_type':'radar'})
record('目标','7.3 管理员-创建目标', code, 'SUCCESS', code, body[:120])
if code < 300:
    eid = json.loads(body).get('emitter_id') or json.loads(body).get('data',{}).get('emitter_id')
    if eid:
        # 7.4 目标详情
        code, body = op.call('GET',f'/api/emitters/{eid}')
        record('目标','7.4 目标详情', code, 200, code)
        # 7.5 管理员更新目标
        code, body = admin.call('PUT',f'/api/emitters/{eid}',{'emitter_name':'QA改名'})
        record('目标','7.5 管理员-更新目标', code, 'NO_CRASH', code)
        # 7.6 普通用户更新目标（应 403）
        code, _ = op.call('PUT',f'/api/emitters/{eid}',{'emitter_name':'op改'})
        record('目标','7.6 普通用户-更新目标应403', code, 403, code)
        # 7.7 普通用户删除目标（应 403）
        code, _ = op.call('DELETE',f'/api/emitters/{eid}')
        record('目标','7.7 普通用户-删除目标应403', code, 403, code)
        # 7.8 管理员删除目标
        code, body = admin.call('DELETE',f'/api/emitters/{eid}')
        record('目标','7.8 管理员-删除目标', code, 'NO_CRASH', code)

print('\n' + '=' * 70)
print('功能区 8: 管理员 - 算法管理')
print('=' * 70)

# 8.1 算法列表
code, body = admin.call('GET','/api/admin/algorithms')
record('算法','8.1 算法列表', code, 200, code)
algos = json.loads(body).get('algorithms', []) if code == 200 else []
# 8.2 算法测试
if algos:
    aid = algos[0]['algorithm_id']
    code, body = admin.call('POST',f'/api/admin/algorithms/{aid}/test')
    record('算法','8.2 算法自检', code, 200, code)
    # 8.3 修改算法参数 - 未定义参数（应拒）
    code, body = admin.call('PUT',f'/api/admin/algorithms/{aid}/params',{'params':{'__undefined__param__':'x'}})
    record('算法','8.3 未定义参数应拒', code, 403, code)
    # 8.4 启用/禁用
    code, body = admin.call('PUT',f'/api/admin/algorithms/{aid}/enable',{'enabled':True})
    record('算法','8.4 启用算法', code, 'NO_CRASH', code)

# 8.5 普通用户访问算法管理
code, _ = op.call('GET','/api/admin/algorithms')
record('算法','8.5 普通用户访问应403', code, 403, code)

print('\n' + '=' * 70)
print('功能区 9: 管理员 - 用户管理')
print('=' * 70)

# 9.1 用户列表
code, body = admin.call('GET','/api/admin/users')
record('用户','9.1 用户列表', code, 200, code)
# 9.2 创建用户 - 弱密码
code, _ = admin.call('POST','/api/admin/users',{'username':'qaweak','password':'123','role':'user'})
record('用户','9.2 弱密码建号应400', code, 400, code)
# 9.3 创建用户 - 仅字母（Bug#3 修复后应400）
code, _ = admin.call('POST','/api/admin/users',{'username':'qaletters','password':'abcdefghi','role':'user'})
record('用户','9.3 仅字母建号应400(Bug#3)', code, 400, code)
# 9.4 创建用户 - 合规密码
code, body = admin.call('POST','/api/admin/users',{'username':'qanormal','password':'Qa123456','role':'user'})
record('用户','9.4 合规建号', code, 201, code)
if code == 201:
    new_uid = json.loads(body)['user_id']
    # 9.5 修改用户角色
    code, _ = admin.call('PUT',f'/api/admin/users/{new_uid}',{'display_name':'改名了'})
    record('用户','9.5 修改用户', code, 200, code)
    # 9.6 重置密码 - 弱密码
    code, _ = admin.call('PUT',f'/api/admin/users/{new_uid}/password',{'password':'123'})
    record('用户','9.6 弱密码重置应400', code, 400, code)
    # 9.7 重置密码 - 合规
    code, _ = admin.call('PUT',f'/api/admin/users/{new_uid}/password',{'password':'NewQa123'})
    record('用户','9.7 合规重置密码', code, 200, code)
    # 9.8 删除用户
    code, _ = admin.call('DELETE',f'/api/admin/users/{new_uid}')
    record('用户','9.8 删除用户', code, 200, code)
# 9.9 admin 不能删自己
me = json.loads(admin.call('GET','/api/auth/me')[1])
code, _ = admin.call('DELETE',f'/api/admin/users/{me["user_id"]}')
record('用户','9.9 不能删除自己应403', code, 403, code)

print('\n' + '=' * 70)
print('功能区 10: 管理员 - 操作日志')
print('=' * 70)

code, body = admin.call('GET','/api/admin/logs')
record('日志','10.1 操作日志', code, 200, code)
code, body = admin.call('GET','/api/admin/logs?page=1&page_size=10')
record('日志','10.2 日志分页', code, 200, code)
code, body = admin.call('GET','/api/admin/logs?action=create_user')
record('日志','10.3 日志按动作过滤', code, 200, code)

print('\n' + '=' * 70)
print('功能区 11: 验证实验室（管理员）')
print('=' * 70)

# 11.1 取一个 sorting 算法做 lab 运行
sorting_algo = next((a for a in algos if a['algorithm_type']=='sorting'), None)
if sorting_algo:
    # 11.1 启动 lab 运行
    code, body = admin.call('POST','/api/lab/runs',{
        'algorithm_id': sorting_algo['algorithm_id'],
        'input_file': None,
        'params': {}
    })
    record('验证','11.1 启动lab运行(sorting)', code, 'NO_CRASH', code, body[:120])
    # 11.2 取不存在的 run
    code, body = admin.call('GET','/api/lab/runs/LAB_NOTEXST')
    record('验证','11.2 取不存在run', code, 'NO_CRASH', code)

# 11.3 普通用户访问 lab
code, _ = op.call('GET','/api/lab/runs/LAB_GHOST000')
record('验证','11.3 普通用户访问lab应403', code, 403, code)

print('\n' + '=' * 70)
print('功能区 12: 账户设置（个人资料/改密）')
print('=' * 70)

# 12.1 修改个人资料
code, body = op.call('PUT','/api/auth/profile',{'display_name':'Operator改名'})
record('账户','12.1 修改个人资料', code, 200, code)
# 12.2 改密 - 旧密码错
code, _ = op.call('PUT','/api/auth/password',{'old_password':'WRONG','new_password':'NewOp123'})
record('账户','12.2 旧密码错误应400', code, 400, code)
# 12.3 改密 - 弱密码
code, _ = op.call('PUT','/api/auth/password',{'old_password':'Operator@2026','new_password':'weak'})
record('账户','12.3 弱密码应400', code, 400, code)

print('\n' + '=' * 70)
print('功能区 13: 越权访问（横向/纵向）')
print('=' * 70)

# 13.1 普通用户访问 admin 用户管理
code, _ = op.call('GET','/api/admin/users')
record('越权','13.1 普通用户→admin用户管理应403', code, 403, code)
# 13.2 普通用户访问 admin 算法管理
code, _ = op.call('GET','/api/admin/algorithms')
record('越权','13.2 普通用户→admin算法管理应403', code, 403, code)
# 13.3 普通用户访问 admin 日志
code, _ = op.call('GET','/api/admin/logs')
record('越权','13.3 普通用户→admin日志应403', code, 403, code)
# 13.4 横向越权：op 访问 admin 创建的任务
code, body = admin.call('POST','/api/tasks',{'task_name':'admin任务'})
admin_tid = json.loads(body)['task_id'] if code == 201 else None
if admin_tid:
    code, _ = op.call('GET',f'/api/tasks/{admin_tid}')
    record('越权','13.4 op→admin任务详情应403/404', code, (403,404), code)
    code, _ = op.call('DELETE',f'/api/tasks/{admin_tid}')
    record('越权','13.5 op删除admin任务应403/404', code, (403,404), code)

print('\n' + '=' * 70)
print('功能区 14: 输入校验与边界')
print('=' * 70)

# 14.1 SQL 注入字符在 task_name
code, _ = op.call('POST','/api/tasks',{'task_name':"'; DROP TABLE; --"})
record('边界','14.1 SQL注入字符', code, 'NO_CRASH', code)
# 14.2 XSS 字符
code, _ = op.call('POST','/api/tasks',{'task_name':'<script>alert(1)</script>'})
record('边界','14.2 XSS字符', code, 'NO_CRASH', code)
# 14.3 极长 description（Bug#2 修复后应422）
code, _ = op.call('POST','/api/tasks',{'task_name':'ok','description':'D'*100000})
record('边界','14.3 超长description应422(Bug#2)', code, 422, code)
# 14.4 负数分页
code, _ = op.call('GET','/api/tasks?page=-1')
record('边界','14.4 负数分页应422', code, 422, code)
# 14.5 超大分页
code, _ = op.call('GET','/api/tasks?page_size=99999')
record('边界','14.5 超大分页应422', code, 422, code)


# ============ 汇总 ============
print('\n\n' + '=' * 70)
print('测试汇总')
print('=' * 70)
total = len(results)
passed = sum(1 for r in results if r[2] == 'PASS')
failed = [r for r in results if r[2] != 'PASS']
print(f'总数: {total}  通过: {passed}  失败: {len(failed)}')
print()
if failed:
    print('失败项:')
    for cat, name, tag, exp, act, note in failed:
        print(f'  [{tag}] {cat}/{name}: 期望={exp} 实际={act} {note}')
