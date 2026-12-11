# MySQL 出租车行程查询实验复现指南

## 1. 提交文件及用途

实验报告提交为 **PDF 文件**。下表中的路径以完整交付包解压后的项目根目录为基准。请保留目录结构，后续命令均在该目录运行。

| 文件名或目录 | 对应作业材料 | 在实验中的功能 |
| --- | --- | --- |
| `研究报告.pdf` | 研究报告 | 介绍研究意义、实验方法、实验结果、相关工作对照和结论 |
| `README.md` | 环境清单、复现说明 | 本指南，说明配置、执行顺序、命令和预期结果 |
| `compose.disk.yaml` | 环境与配置 | 定义 MySQL 容器、磁盘数据目录、密码读取方式及健康检查 |
| `reproduce.sh` | 复现脚本 | 统一入口，调用初始化、存储实验、并发实验及汇总程序 |
| `mysql-8.4-linux-amd64.tar` | 环境配套文件 | 离线 MySQL 镜像，用于建立实验数据库环境 |
| `data/yellow_tripdata_2024-01.parquet` | 原始业务数据 | TLC 原始行程文件，共 2,964,624 行 |
| `taxi-pilot/make_sample.py` | 源代码 | 从原文件每 30 行取一行并筛选有效记录，生成实验样本 |
| `taxi-pilot/pilot.sql.gz` | 中间业务数据 | 压缩后的导入 SQL，包含实验使用的 98,821 条记录 |
| `taxi-pilot/run_disk_pilot.sh` | 源代码、复现脚本 | 建表、导入样本、检查计数并记录基线执行计划 |
| `run_disk_index.py` | 源代码、复现脚本 | 创建联合索引副本，测量两组单连接查询耗时 |
| `taxi-storage-pilot/run_storage_pilot.py` | 源代码、复现脚本 | 比较虚拟磁盘 ext4 与内存文件系统 tmpfs 的查询性能 |
| `taxi-storage-pilot/run_disk_index.py` | 源代码 | 存储实验复用的索引测量代码 |
| `taxi-vcpu/vcpu_bench.py` | 源代码、复现脚本 | 测量不同核数、索引和并发组合下的 QPS、延迟与 CPU 用量 |
| `taxi-vcpu/pymysql/` | 软件依赖 | PyMySQL 1.1.1 驱动源码，供压测程序离线导入；保留其中全部模块 |
| `taxi-vcpu/PyMySQL-LICENSE` | 依赖许可证 | PyMySQL 许可证，与驱动一起保留 |
| `taxi-vcpu/PyMySQL-METADATA` | 依赖版本记录 | 驱动版本、作者和依赖信息 |
| `review_vcpu.py` | 源代码、结果处理脚本 | 对照四次 vCPU 运行，生成原实验和复测的汇总 CSV |
| `verify_evidence.py` | 源代码、核验脚本 | 从逐请求记录核对查询顺序、返回计数和延迟分位数 |
| `evidence/results/` | 原始、中间与结果数据 | 作者实测证据，各类文件的作用见第 7 节 |

**目录说明。** 按下一节的 Git 与 Git LFS 命令克隆仓库并下载数据后，即可获得本实验所需的源码、配置、依赖和数据文件。仓库根目录中包含 `README.md`、`reproduce.sh`、`compose.disk.yaml` 以及各实验子目录，后续命令均在该根目录执行。重新运行实验产生的结果写入 `results/`，作者原实验的测量记录保存在 `evidence/results/`，可用于核验与对照。

## 从 GitHub 获取完整材料

仓库中的 MySQL 镜像与原始 Parquet 使用 Git LFS 保存。在 Ubuntu 中安装 Git LFS，并克隆仓库：

```bash
sudo apt update
sudo apt install -y git git-lfs
git lfs install
git clone https://github.com/sherryt63/SystemOptimization_Project2.git "$HOME/taxi-repro"
cd "$HOME/taxi-repro"
git lfs pull
git lfs ls-files
```

该路径直接得到后文所需的项目根目录，可跳过第 3 节的 ZIP 复制与解压，进入第 4 节。核验镜像文件是否完整：

```bash
echo 'bdda3f4a96aa9f8bd35cbe48cfaa47a4e909d3962f3b4b1f8ebacc80543d1ae4  mysql-8.4-linux-amd64.tar' | sha256sum -c -
```

如校验失败，先检查 Git LFS 下载是否成功。实验报告 PDF 将在定稿后补充到仓库。

## 2. 环境与前置条件

### 2.1 原实验环境

| 配置项 | 原实验配置 |
| --- | --- |
| 虚拟化平台 | Windows 宿主机上的 VMware Workstation |
| 虚拟机操作系统与架构 | Ubuntu 22.04，x86-64 |
| 虚拟机可见处理器型号 | Intel Core i5-1130G7 |
| 虚拟 CPU 配置 | 1 个虚拟插槽，每插槽 2 或 4 核 |
| 虚拟机配置内存 | 8 GiB，各轮保持一致 |
| 主实验数据目录 | 原机 /dev/sda3 上的 ext4 |
| Docker Engine | 29.1.3 |
| Docker Compose | 2.40.3 |
| MySQL | 8.4.13，由随包镜像提供 |
| InnoDB 缓冲池 | 128 MiB |
| Python | 3.10.12 |
| PyMySQL | 1.1.1，随包提供 |
| 样本重建依赖 | pyarrow 20.0.0，仅重新抽样时安装 |

### 2.2 在自己的设备上准备什么

| 条件 | 准备方式或检查要点 |
| --- | --- |
| Ubuntu 虚拟机 | 使用 x86-64 Ubuntu 22.04，可在正常关机后调整为 2 或 4 vCPU |
| 宿主机资源 | 能运行 4 vCPU、8 GiB 的虚拟机，并给宿主系统保留足够资源 |
| 初始核数与内存 | 先配置为 2 vCPU、8 GiB，内存贯穿实验保持一致 |
| 用户权限 | 用普通 Ubuntu 用户登录，并能够执行 sudo |
| Docker | Ubuntu 内运行本地常规 Docker Engine。并发脚本使用本地容器进程和 Unix 套接字路径 |
| Compose | 建议使用原实验的 2.40.3 或兼容版本；存储实验需要支持 `!override` 语法 |
| 基础工具 | Python 3.10 或更高版本、Bash、openssl、gzip、sha256sum、findmnt |
| 存储空间 | 项目放在 Ubuntu 的 ext4 文件系统，建议预留至少 5 GiB；宿主机的虚拟磁盘所在分区也需要空闲空间 |
| 网络 | 基础软件安装和可选的 pyarrow 安装需要联网；MySQL 镜像、样本和数据库驱动均随包提供 |
| 实验控制 | 不同核数下保持数据、索引、内存和并发参数相同，宿主机电源模式一致，尽量保持后台负载稳定 |

基础工具可在 **Ubuntu 终端**安装：

```bash
sudo apt update
sudo apt install -y python3 openssl gzip coreutils util-linux
```

尚未安装 Docker Engine 和 Compose 的设备，可参照 Docker 官方 Ubuntu 安装说明准备这两个组件。来源地址为：

```text
https://docs.docker.com/engine/install/ubuntu/
```

已有 Docker 的设备运行以下检查：

```bash
sudo systemctl start docker
sudo docker version
sudo docker compose version
python3 --version
nproc
free -h
```

Docker 应同时显示 Client 和 Server，Compose 应显示 v2 版本。`nproc` 初始应为 `2`。Ubuntu 显示的可用物理内存总量可能略小于 VMware 配置的 8 GiB。

## 3. 复制交付包并解压

### 3.1 将文件放入 Ubuntu

把 `MySQL出租车查询优化-交付包.zip` 复制到 Ubuntu，可通过 VMware 共享文件夹、文件拖放或已经配置好的 SSH 传输。

如使用 Windows PowerShell 的 scp，下面以用户名 `sherry`、IP `192.168.152.129` 为例。请替换成自己的 Windows 文件路径、Ubuntu 用户名和 IP。Ubuntu IP 可在 Ubuntu 终端执行 `hostname -I` 查看。

```powershell
scp.exe "C:\研究生\研一\系统优化\MySQL出租车查询优化-交付包.zip" sherry@192.168.152.129:/home/sherry/
```

### 3.2 在 Ubuntu 解压

从此处开始，所有 bash 命令都在 **Ubuntu 终端**执行。先查找收到的文件：

```bash
find "$HOME" -maxdepth 3 -type f -name '*交付包.zip' 2>/dev/null
```

假设文件位于 `$HOME/MySQL出租车查询优化-交付包.zip`，执行下列命令。如果文件在“下载”目录，请相应替换第一条命令的压缩包路径。

```bash
python3 -m zipfile -e "$HOME/MySQL出租车查询优化-交付包.zip" "$HOME/taxi-repro"
cd "$HOME/taxi-repro"
ls
findmnt -T "$PWD" -o TARGET,SOURCE,FSTYPE
df -h .
```

使用新的 `taxi-repro` 目录，以便从空数据库开始实验。目录名使用小写英文字母和连字符，便于 Compose 识别。应能看到 `reproduce.sh`、`compose.disk.yaml`、`taxi-pilot/`、`taxi-vcpu/`、`evidence/` 及镜像归档。文件系统应为 ext4，设备名可与原机不同。

## 4. 核验作者已有的证据

这一步读取包内作者原有的测量记录并重算汇总：

```bash
cd "$HOME/taxi-repro"
python3 verify_evidence.py evidence/results
python3 review_vcpu.py --results evidence/results
```

第一条预期报告四个批次通过检查，并显示 `196608 verified requests`。第二条输出两次对照的 QPS 比值，并重写 `evidence/results/vcpu-four-runs.csv` 汇总文件。逐请求原始记录可供再次核算。

## 5. 重新执行实验

### 5.1 初始化与索引实验

先确认 VMware 为 **2 vCPU、8 GiB 内存**，然后运行：

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh setup
```

输入 Ubuntu sudo 密码。程序依次校验并导入镜像、生成随机数据库密码、启动 MySQL、导入样本、创建索引副本并执行对照。

| 检查项 | 预期结果 |
| --- | --- |
| 镜像校验与导入 | 校验成功，导入 mysql:8.4 |
| MySQL 服务 | 容器显示 Healthy |
| 样本行数 | sample_rows=98821 |
| 区域 132、1 月 15—21 日计数 | matching_trips=1076 |
| 原表执行计划 | Table scan |
| 联合索引表执行计划 | Covering index range scan，使用 idx_zone_pickup |
| 正式计时 | 两组各 100 次，之前各预热 5 次 |
| 输出目录 | results/disk-pilot-*、results/disk-index-* |

原实验单连接 P50 为 22.471 ms 和 0.578 ms。自己的设备会产生不同耗时，应先验证数据、计数和计划，再比较同一批次内的两组结果。

程序在项目根目录生成 `mysql-root-password`，在 `var/mysql-disk/` 保存 MySQL 数据。保留它们，供后面的实验使用。

### 5.2 补充存储实验

保持 2 vCPU 以及相同内存配置，执行：

```bash
cd "$HOME/taxi-repro"
bash reproduce.sh storage
```

程序在 ext4 和 tmpfs 中各运行一份相同样本，分别测量有无联合索引。每组先预热 5 次、正式计时 100 次。tmpfs 数据目录上限为 1.5 GiB，临时实例在结束后自动移除。

结果写入 `results/storage-*/`。其中 `disk/`、`tmpfs/` 分别保存各组数据，`environment.json` 保存存储与数据库环境，`comparison.txt` 保存存储间 P50 比值。

### 5.3 原实验第一步：2 vCPU

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh cpu2
```

确认 `nproc` 为 `2`。程序测量有无联合索引与 1、2、4、8 并发的组合，每个条件自动重复 3 轮。每轮正式请求总数为 2,048 次，由全部客户端共同完成。

等到出现 `Completed results/vcpu2-...`，记录目录名，再正常关机：

```bash
sudo poweroff
```

### 5.4 原实验第二步：4 vCPU

等待 Ubuntu 完全关机，在 VMware 的“编辑虚拟机设置 → 硬件 → 处理器”中设置：

| 参数 | 设置值 |
| --- | --- |
| 处理器数量 | 1 |
| 每个处理器的内核数量 | 4 |
| 处理器内核总数 | 4 |
| 内存 | 保持 8 GiB |

启动 Ubuntu，执行：

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh cpu4
```

确认 `nproc` 为 `4`，等到 `Completed results/vcpu4-...` 并记录目录名。

### 5.5 反向复测第一步：保持 4 vCPU

保持 4 vCPU 配置，重启 Ubuntu：

```bash
sudo reboot
```

重新登录后运行：

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh cpu4
```

等到 Completed，记录新目录名，再执行：

```bash
sudo poweroff
```

### 5.6 反向复测第二步：改回 2 vCPU

在 VMware 中将“每个处理器的内核数量”改回 2，处理器数量保持 1，内存保持 8 GiB。启动 Ubuntu，执行：

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh cpu2
```

确认 `nproc` 为 `2`，等待 Completed。至此，共完成 **2→4→4→2 vCPU** 四次运行。每次包含 8 个条件各 3 轮，合计 96 个条件轮次、196,608 次正式请求；每轮另外执行 16 种查询各一次预热。

### 5.7 汇总原实验与复测

```bash
cd "$HOME/taxi-repro"
bash reproduce.sh compare
cat results/vcpu-four-runs.csv
```

该入口要求 `results/` 中恰有两次完整的 2 vCPU 和两次完整的 4 vCPU 运行。它按各核数的运行先后，将第一次 2 核与第一次 4 核配对，第二次 2 核与第二次 4 核配对；第二次对照实际上先运行 4 核再运行 2 核。

如果已有更多运行批次，手动选择四个目录。下面使用原实验目录名作为示例，执行时替换为自己记录的名称：

```bash
python3 review_vcpu.py --first2 vcpu2-sw7d570j --first4 vcpu4-_na9yuen --new2 vcpu2-c9we569q --new4 vcpu4-m4_h2t8p
```

`QPS ratio(4/2)` 是相同索引状态、相同并发数下 4 vCPU QPS 除以 2 vCPU QPS。大于 1 表示扩核后吞吐提高，小于 1 表示下降。结合 P95、MySQL CPU 用量和客户端 CPU 用量分析，记录自己设备上的实测结论。

### 5.8 停止与恢复数据库服务

测量完成后可停止磁盘实例，结果文件保留在项目目录：

```bash
cd "$HOME/taxi-repro"
sudo docker compose -f compose.disk.yaml stop
```

后续重新启动：

```bash
sudo docker compose -f compose.disk.yaml up -d --wait --wait-timeout 180
```

## 6. 从原始数据重建样本

第 5 节可以直接使用随包的样本。若需要核验抽样过程，在 Ubuntu 中执行：

```bash
cd "$HOME/taxi-repro"
sudo apt install -y python3-venv
python3 -m venv .venv-sample
.venv-sample/bin/python -m pip install pyarrow==20.0.0
.venv-sample/bin/python taxi-pilot/make_sample.py data/yellow_tripdata_2024-01.parquet
```

预期输出包含 `source_rows=2964624 pilot_rows=98821 query_matches=1076`。该步骤会重建 `taxi-pilot/pilot.sql.gz`，随后检查解压后的 SQL 哈希：

```bash
gzip -dc taxi-pilot/pilot.sql.gz | sha256sum
```

预期为：

```text
893e224e0e9614b0a3825025ba1e24187a0e896e41e7cb736db6a8bab48872f4
```

## 7. 原始、中间与结果文件的查看方法

| 相对路径或文件名 | 内容及用途 |
| --- | --- |
| data/yellow_tripdata_2024-01.parquet | TLC 原始行程数据 |
| taxi-pilot/pilot.sql.gz | 抽样得到的导入 SQL |
| results/disk-pilot-*/baseline.txt | 导入与计数验证、初始执行计划 |
| results/disk-index-*/timings.csv | 单连接索引实验逐次数据库端计时与扫描行数 |
| results/disk-index-*/plans.txt、summary.txt | 两种访问路径和延迟汇总 |
| results/storage-*/disk/、tmpfs/ | 两种存储位置下的计划、逐次耗时和汇总 |
| results/storage-*/environment.json | 存储对照的镜像、挂载与缓冲池配置 |
| results/storage-*/compose.ram.yaml | 临时存储实例的启动覆盖配置 |
| results/storage-*/comparison.txt | 两种存储间的 P50 对照 |
| results/vcpu2-*/、results/vcpu4-*/ | 每次完整的并发压测记录 |
| 并发目录下 environment.json | 核数、数据库版本、镜像、缓冲池和脚本哈希等环境 |
| 并发目录下 plans.txt | 两组的执行计划 |
| 并发目录下 queries.csv | 每次查询的条件、客户端、返回计数和耗时 |
| 并发目录下 trials.csv | 每轮的 QPS、P50、P95 和 CPU 用量 |
| 并发目录下 summary.json | 各条件三个轮次的中位数 |
| 并发目录下 comparison.txt（若有） | 原独立并发脚本 compare 模式生成的最近两次运行对照 |
| results/vcpu-four-runs.csv | 原实验与复测的四次运行汇总 |
| evidence/results/ 下同类文件 | 作者实际测量的对应记录 |

单连接实验记录数据库端执行耗时；并发实验从客户端发出查询计时至收到结果。比较时使用同一测量口径。

每轮 P50 是中位数；P95 是耗时排序后的第 ceil(0.95×样本数) 项。并发汇总表中，每个条件的 QPS、P95 和 CPU 用量分别取三个轮次的中位数。

## 8. 常见问题

| 提示或现象 | 检查与处理 |
| --- | --- |
| 找不到 reproduce.sh | 执行 `pwd`、`ls`，进入完整包的项目根目录 |
| Docker 无法连接服务 | 执行 `sudo systemctl start docker`，再检查 `sudo docker version` |
| Compose 不识别 !override | 检查 `sudo docker compose version`，使用原实验版本或支持该语法的版本 |
| Expected 2/4 online/available vCPUs | 检查 `nproc`、`lscpu`，正常关机修改 VMware 核数后再启动 |
| Expected the ext4 disk instance | 用 `findmnt -T "$PWD" -o TARGET,SOURCE,FSTYPE` 检查，项目应放在 Ubuntu ext4 上 |
| MySQL 健康检查超时 | 查看下面的容器日志和磁盘空间，处理初始化错误后重跑 |
| 样本哈希或计数校验失败 | 检查传输完整性及样本版本，保留报错和已有记录进行定位 |
| 与报告耗时不一致 | 核对环境、正确性和执行计划，再比较本机同批对照；宿主机与调度会影响绝对性能 |

MySQL 日志检查命令：

```bash
cd "$HOME/taxi-repro"
sudo docker compose -f compose.disk.yaml logs --tail 80 db
```

## 9. AI 辅助及交付说明

Codex 用于辅助编写脚本、复核测量结果和整理报告草稿。实际性能测量在作者的 Ubuntu 虚拟机上执行，逐请求结果已随包保存。接收者使用本包确定性代码、指定版本的 MySQL 和 Python 依赖进行复现，无需调用 AI 模型或配置 API 密钥。

发布交付包时放入定稿的 `研究报告.pdf`，并保留本指南、源码、环境配置、依赖许可证、原始数据和实测证据。项目运行生成的 `mysql-root-password` 和 `var/mysql-disk/` 供本机后续实验使用；接收者通过初始化生成自己的密码与数据库。发布前确认 PDF 内容与最终定稿一致。
