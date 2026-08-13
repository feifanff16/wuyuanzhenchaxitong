# 无源侦察数据分析系统部署文档

## 1. 部署目标

本文档用于指导在一台新的 Windows 电脑上部署本项目，包括软件下载、项目代码拉取、后端 Python 环境配置、前端 Node.js 环境配置、运行参数配置、启动方式和后续 Git 同步流程。

适用项目仓库：

```text
https://github.com/feifanff16/wuyuanzhenchaxitong.git
```

推荐部署系统：

```text
Windows 10 / Windows 11 64 位
```

## 2. 需要安装的软件

### 2.1 Git

用途：从 GitHub 拉取项目代码、后续同步项目修改。

下载地址：

```text
https://git-scm.com/install/windows
```

安装时大部分选项保持默认即可。安装完成后，在 PowerShell 中检查：

```powershell
git --version
```

### 2.2 Miniconda

用途：创建和管理后端 Python 环境。

下载地址：

```text
https://www.anaconda.com/docs/getting-started/miniconda/install/windows-gui-install
```

建议安装 Miniconda，而不是直接使用系统 Python。项目后端依赖包括 `torch`、`scipy`、`scikit-learn`、`numba` 等科学计算和模型相关库，使用 Conda 环境更稳定。

安装完成后，在 PowerShell 中检查：

```powershell
conda --version
```

如果 PowerShell 找不到 `conda`，可以打开 “Anaconda Prompt” 执行后续 Conda 命令。

### 2.3 Node.js LTS

用途：安装和运行前端 Vue/Vite 项目。

下载地址：

```text
https://nodejs.org/en/download
```

建议安装官方 LTS 版本。安装完成后检查：

```powershell
node -v
npm -v
```

### 2.4 VS Code，可选

用途：编辑代码和配置文件。

下载地址：

```text
https://code.visualstudio.com/
```

### 2.5 Microsoft Word，可选

如果需要生成或转换 Word/PDF 报告，Windows 上安装 Microsoft Word 会更稳。

### 2.6 GTK3 Runtime，可选

项目依赖 `weasyprint`。如果后续 PDF 生成时报 GTK/Pango 相关错误，再安装 GTK3 Runtime。

## 3. 拉取项目代码

打开 PowerShell，选择一个项目存放目录，例如 `D:\`：

```powershell
cd D:\
git clone https://github.com/feifanff16/wuyuanzhenchaxitong.git
cd wuyuanzhenchaxitong
```

如果要放到其他目录，例如 `E:\design1`：

```powershell
cd E:\design1
git clone https://github.com/feifanff16/wuyuanzhenchaxitong.git
cd wuyuanzhenchaxitong
```

后续本文档以如下路径为例：

```text
D:\wuyuanzhenchaxitong
```

如果你的实际路径不同，请把命令中的路径替换为自己的路径。

## 4. 配置后端 Python 环境

进入项目后端目录前，先创建 Conda 环境。推荐 Python 版本为 `3.10`。

```powershell
conda create -n pdw_recon python=3.10 -y
conda activate pdw_recon
```

进入后端目录：

```powershell
cd D:\wuyuanzhenchaxitong\backend
```

安装后端依赖：

```powershell
pip install -r requirements.txt
```

如果需要运行测试，再安装开发依赖：

```powershell
pip install -r requirements-dev.txt
```

## 5. 配置后端环境变量

后端配置文件模板位于：

```text
backend\.env.example
```

复制一份为正式配置文件：

```powershell
cd D:\wuyuanzhenchaxitong\backend
copy .env.example .env
```

然后编辑：

```text
D:\wuyuanzhenchaxitong\backend\.env
```

重点配置以下内容：

```env
DEBUG=true
DATA_ROOT=D:/PDWReconData
JWT_SECRET=请替换为随机长字符串
SECRET_KEY=请替换为另一个随机长字符串
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

生成随机密钥命令：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

执行两次，分别填入：

```text
JWT_SECRET
SECRET_KEY
```

建议将运行数据目录放在源码目录外，例如：

```text
D:/PDWReconData
```

不要把运行数据目录放到 Git 项目源码中。项目中的 `.gitignore` 已经排除了本地运行数据、日志、`.env` 和依赖目录。

## 6. 初始化数据库

本项目默认使用 SQLite，数据库路径由 `DATA_ROOT` 自动派生。通常路径类似：

```text
D:\PDWReconData\storage\pdw_recon.db
```

进入后端目录并激活环境：

```powershell
conda activate pdw_recon
cd D:\wuyuanzhenchaxitong\backend
```

执行数据库迁移：

```powershell
alembic upgrade head
```

如果项目启动时已经自动处理数据库初始化，这一步可能不是必须，但新电脑部署时建议执行一次。

## 7. 启动后端服务

在后端目录运行：

```powershell
powershell -NoProfile
conda activate pdw_recon
cd D:\wuyuanzhenchaxitong\backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

后端地址：

```text
http://127.0.0.1:8001
```

如果看到 Uvicorn 启动日志，并且没有报错，说明后端启动成功。

## 8. 配置并启动前端

打开新的 PowerShell 窗口，进入前端目录：

```powershell
cd D:\wuyuanzhenchaxitong\frontend
```

安装前端依赖：

```powershell
npm install
```

启动前端开发服务：

```powershell
npm run dev
```

前端地址通常是：

```text
http://127.0.0.1:5173
```

如果 Vite 自动选择了其他端口，请使用终端中打印出的实际地址。

## 9. 日常启动流程

以后每次使用项目，需要打开两个终端。

### 9.1 后端终端

```powershell
powershell -NoProfile
conda activate pdw_recon
cd D:\wuyuanzhenchaxitong\backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

### 9.2 前端终端

```powershell
powershell -NoProfile
cd D:\wuyuanzhenchaxitong\frontend
npm run dev
```

浏览器访问：

```text
http://127.0.0.1:5173
```

## 10. Git 同步流程

### 10.1 新电脑获取最新代码

```powershell
cd D:\wuyuanzhenchaxitong
git pull
```

### 10.2 当前电脑修改后上传

```powershell
git status
git add .
git commit -m "说明本次修改内容"
git push
```

### 10.3 另一台电脑同步修改

```powershell
cd D:\wuyuanzhenchaxitong
git pull
```

建议养成以下习惯：

```text
开始工作前：git pull
完成修改后：git add . -> git commit -> git push
```

## 11. 识别模型在线训练部署条件

当前规划的第一阶段是本机在线训练，不需要额外训练服务器。关系如下：

```text
浏览器前端
  -> FastAPI 后端
  -> 本机 Python 训练进程
  -> DATA_ROOT/storage/recognition_training/
  -> 生成识别模型版本记录
```

也就是说，运行平台的这台电脑同时负责执行识别模型训练。

本机训练需要满足：

```text
[ ] 已安装 backend/requirements.txt 中的依赖
[ ] PyTorch 可正常 import
[ ] 磁盘空间足够保存训练数据、日志和模型文件
[ ] CPU 性能够用；如需加速，可另行配置 NVIDIA GPU/CUDA
[ ] DATA_ROOT 指向源码目录外部
```

第一版识别训练优先接入中山识别模型：

```text
algorithm_id = zhongshan_recognition_v1
```

训练数据第一版建议使用 CSV 文件，文件名遵循训练脚本约定：

```text
PDW_receiver*.csv
PDWnew_receiver*.csv
```

训练产物保存位置示例：

```text
D:\PDWReconData\storage\recognition_training\{job_id}\
  dataset\
  logs\train.log
  output\model.pt
  training_config.json
```

如果后续要改成服务器训练，关系会变为：

```text
用户电脑浏览器
  -> 平台后端
  -> 独立训练服务器/GPU
  -> 模型文件回传或注册到平台
```

服务器训练需要额外准备训练服务器、GPU 驱动/CUDA、远程任务调度、模型文件同步和访问权限控制。建议先把本机训练跑通，再升级为服务器训练。

## 12. 不会通过 Git 同步的内容

以下内容不会从 GitHub 自动同步，需要每台电脑单独配置或安装：

```text
backend/.env
backend/runtime-data/
frontend/node_modules/
Python Conda 环境
本地数据库和运行日志
```

这是正常设计。Git 只同步源码和必要配置模板，不同步本地密钥、运行数据和依赖缓存。

## 13. 常见问题

### 12.1 PowerShell 提示 profile.ps1 无法加载

可以使用：

```powershell
powershell -NoProfile
```

再执行启动命令。

### 12.2 npm install 很慢

可以切换 npm 镜像：

```powershell
npm config set registry https://registry.npmmirror.com
npm install
```

### 12.3 pip install 很慢

可以临时使用国内镜像：

```powershell
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 12.4 GitHub 连接失败

先确认浏览器能否打开：

```text
https://github.com/feifanff16/wuyuanzhenchaxitong
```

如果浏览器也无法打开，说明当前网络无法访问 GitHub，需要更换网络环境。

### 12.5 后端端口被占用

如果 `8001` 被占用，可以换端口：

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

同时需要确认前端 API 配置是否仍指向正确后端地址。

### 12.6 前端端口不是 5173

Vite 会在端口占用时自动选择其他端口。以前端终端输出的地址为准。

## 14. 部署完成检查清单

完成部署后，逐项确认：

```text
[ ] git --version 可正常输出
[ ] conda --version 可正常输出
[ ] node -v 和 npm -v 可正常输出
[ ] 项目代码已 clone 到本地
[ ] Conda 环境 pdw_recon 已创建
[ ] backend/requirements.txt 已安装完成
[ ] backend/.env 已创建并配置密钥
[ ] DATA_ROOT 指向源码目录外部
[ ] alembic upgrade head 执行完成
[ ] 后端 http://127.0.0.1:8001 可启动
[ ] frontend/npm install 已完成
[ ] 前端 npm run dev 可启动
[ ] 浏览器可打开 http://127.0.0.1:5173
```

## 15. 推荐目录结构

推荐新电脑最终形成如下结构：

```text
D:\
  wuyuanzhenchaxitong\
    backend\
    frontend\
    algorithms\
    release\
    STARTUP.md
    DEPLOYMENT.md

D:\
  PDWReconData\
    storage\
    logs\
```

源码和运行数据分离，后续升级、同步和备份都会更清晰。
