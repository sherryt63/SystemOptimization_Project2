# MySQL 出租车行程查询实验复现指南

## 1. 提交文件及用途

实验报告提交为 **PDF 文件**。下表中的路径以从 GitHub 克隆得到的仓库根目录为基准。请保留目录结构，后续命令均在该目录运行。

| 文件名或目录 | 对应作业材料 | 在实验中的功能 |
| --- | --- | --- |
| `MySQL出租车查询优化研究报告.pdf` | 研究报告 | 介绍研究意义、实验方法、实验结果、相关工作对照和结论 |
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

**目录说明。** 按第 3 节克隆仓库并通过 Git LFS 下载镜像和原始数据后，即可获得复现所需文件。仓库根目录包含 `README.md`、`reproduce.sh`、`compose.disk.yaml` 和各实验子目录，后续命令在该目录执行。新测量结果写入 `results/`，作者实测记录保存在 `evidence/results/`。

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
| MySQL | 8.4.13，由仓库中的离线镜像提供 |
| InnoDB 缓冲池 | 128 MiB |
| Python | 3.10.12 |
| PyMySQL | 1.1.1，随仓库提供 |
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
| 网络 | 基础软件安装和可选的 pyarrow 安装需要联网；MySQL 镜像、样本和数据库驱动均随仓库提供 |
| 实验控制 | 不同核数下保持数据、索引、内存和并发参数相同，宿主机电源模式一致，尽量保持后台负载稳定 |

基础工具可在 **Ubuntu 终端**安装：

```bash
sudo apt update
sudo apt install -y python3 openssl gzip coreutils util-linux
```

**首次安装 Docker Engine 和 Compose。** 以下步骤适用于尚未安装 Docker 的 Ubuntu 22.04 虚拟机，需要能够访问 Ubuntu 软件源和 Docker 官方软件源。所有命令均在 Ubuntu 终端中执行。

如果已经安装 Docker，先执行 `sudo docker version` 和 `sudo docker compose version`。两条命令均成功且 Compose 支持本实验配置时，可直接进入后面的环境检查。

**第 1 步，安装证书与下载工具，并导入 Docker 官方签名密钥。**

```bash
sudo apt update
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo /usr/bin/curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
```

**第 2 步，添加 Docker 官方 APT 软件源。** 请完整复制下面的代码块，包括最后一行 `EOF`。命令会自动读取 Ubuntu 发行版代号和处理器架构。

```bash
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
```

**第 3 步，安装 Docker Engine、命令行工具、容器运行时、Buildx 和 Compose 插件。**

```bash
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

其中 `docker-compose-plugin` 提供本实验使用的 `docker compose` 命令。上述步骤安装官方软件源当时提供的稳定版本，版本号可能与第 2.1 节记录的原实验版本不同，请保留自己设备的版本信息。

**第 4 步，启动 Docker、设置开机启动并检查安装结果。**

```bash
sudo systemctl enable --now docker
sudo systemctl is-active docker
sudo docker version
sudo docker compose version
```

预期服务状态为 `active`，`docker version` 同时显示 Client 和 Server 信息，Compose 显示版本号。若某步报错，先处理该步错误再继续。后续初始化会用仓库中的离线镜像验证容器运行。

**安装完成后，或已有 Docker 的设备，统一运行以下环境检查。**

```bash
sudo systemctl start docker
sudo docker version
sudo docker compose version
python3 --version
nproc
free -h
```

Docker 应同时显示 Client 和 Server，Compose 应显示 v2 版本。`nproc` 初始应为 `2`。Ubuntu 显示的可用物理内存总量可能略小于 VMware 配置的 8 GiB。

## 3. 从 GitHub 获取项目

### 3.1 安装 Git 与 Git LFS

从本节开始，所有命令都在 **Ubuntu 虚拟机的终端**执行。先完成第 2 节的基础环境准备，再安装用于下载项目的工具：

```bash
sudo apt update
sudo apt install -y git git-lfs
git lfs install
git --version
git lfs version
```

仓库使用 Git 保存源码、配置和实测记录，使用 Git LFS 保存 MySQL 镜像和原始 Parquet 数据。后面的镜像与数据校验用于确认下载到了完整文件。

### 3.2 克隆仓库并下载大文件

下面统一把项目放在 Ubuntu 的 `$HOME/taxi-repro`。首次克隆时使用尚未存在的目录：

```bash
git clone https://github.com/sherryt63/SystemOptimization_Project2.git "$HOME/taxi-repro"
cd "$HOME/taxi-repro"
git lfs pull
git lfs ls-files
git rev-parse HEAD
```

`git lfs ls-files` 应列出 `mysql-8.4-linux-amd64.tar` 和 `data/yellow_tripdata_2024-01.parquet`。`git rev-parse HEAD` 输出此次使用的源码提交编号，复现记录中可保留该编号。

如果已经按本指南克隆过同一仓库，进入该目录继续下载大文件即可：

```bash
cd "$HOME/taxi-repro"
git remote get-url origin
git lfs pull
```

确认 origin 指向本项目仓库。尚未开始测量时，可从第 3.3 节继续；已运行过的实例与结果会保留在该目录中，重复测量时按第 5.7 节选择正确批次。

### 3.3 检查目录、文件完整性与磁盘

```bash
cd "$HOME/taxi-repro"
ls
git lfs fsck
echo 'bdda3f4a96aa9f8bd35cbe48cfaa47a4e909d3962f3b4b1f8ebacc80543d1ae4  mysql-8.4-linux-amd64.tar' | sha256sum -c -
echo 'c4d59da7bbc8abaeeeb1727947ee93d9891a71acb42854bd80db1571b2030510  data/yellow_tripdata_2024-01.parquet' | sha256sum -c -
findmnt -T "$PWD" -o TARGET,SOURCE,FSTYPE
df -h .
```

两条 SHA256 校验均应成功。若读到的是很小的 LFS 指针文件，校验会失败，先解决 LFS 下载问题再继续。镜像归档约 220 MiB，原始 Parquet 约 48 MiB。

根目录应包含 `reproduce.sh`、`compose.disk.yaml`、`taxi-pilot/`、`taxi-vcpu/`、`taxi-storage-pilot/`、`data/`、`evidence/` 和镜像归档。文件系统应为 ext4，实际设备名可以与原机不同。到此已完成项目获取，可继续核验证据并初始化实验。

## 4. 核验作者已有的证据

这一步读取仓库中作者实测的记录并重算汇总。在完成第 3 节下载后执行：

```bash
cd "$HOME/taxi-repro"
python3 verify_evidence.py evidence/results
python3 review_vcpu.py --results evidence/results
```

第一条预期报告四个批次通过检查，并显示 `196608 verified requests`。第二条输出两次对照的 QPS 比值，并重写 `evidence/results/vcpu-four-runs.csv` 汇总文件。逐请求原始记录可供再次核算。

## 5. 重新执行实验

### 5.1 初始化与索引实验

完成第 4 节核验后，先确认 VMware 为 **2 vCPU、8 GiB 内存**，并已进入第 3 节克隆的仓库，再运行：

```bash
cd "$HOME/taxi-repro"
nproc
bash reproduce.sh setup
```

输入 Ubuntu sudo 密码。程序使用第 3 节通过 Git LFS 下载的镜像归档，依次校验并导入镜像、生成本机随机数据库密码、启动 MySQL、导入仓库中的 SQL 样本、创建索引副本并执行对照。成功结束后再继续后面的存储和并发实验。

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

完成第 5.1 节后，保持 2 vCPU 以及相同内存配置，执行：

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

在执行压测命令前确认 `nproc` 为 `2`。程序测量有无联合索引与 1、2、4、8 并发的组合，每个条件自动重复 3 轮。每轮正式请求总数为 2,048 次，由全部客户端共同完成。

等到出现 `Completed results/vcpu2-...`，记录目录名，再正常关机：

```bash
sudo poweroff
```

### 5.4 原实验第二步：4 vCPU

项目文件位于虚拟磁盘中，后续启动沿用同一仓库目录。等待 Ubuntu 完全关机，在 VMware 的“编辑虚拟机设置 → 硬件 → 处理器”中设置：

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

在运行压测命令前确认 `nproc` 为 `4`，等到 `Completed results/vcpu4-...` 并记录目录名。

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

在运行压测命令前确认 `nproc` 为 `2`，等待 Completed。至此，共完成 **2→4→4→2 vCPU** 四次运行。每次包含 8 个条件各 3 轮，合计 96 个条件轮次、196,608 次正式请求；每轮另外执行 16 种查询各一次预热。

### 5.7 汇总原实验与复测

```bash
cd "$HOME/taxi-repro"
bash reproduce.sh compare
cat results/vcpu-four-runs.csv
```

该入口要求 `results/` 中恰有两次完整的 2 vCPU 和两次完整的 4 vCPU 运行。它按各核数的运行先后，将第一次 2 核与第一次 4 核配对，第二次 2 核与第二次 4 核配对；第二次对照实际上先运行 4 核再运行 2 核。

如果已有更多运行批次，列出已完成的目录，再输入自己要比较的四个目录名。输入形式为 `vcpu2-...` 或 `vcpu4-...`，与各次 Completed 输出一致：

```bash
cd "$HOME/taxi-repro"
find results -maxdepth 2 -type f -name summary.json
read -r -p "首次 2 vCPU 的目录名：" first2
read -r -p "首次 4 vCPU 的目录名：" first4
read -r -p "复测 2 vCPU 的目录名：" new2
read -r -p "复测 4 vCPU 的目录名：" new4
python3 review_vcpu.py --first2 "$first2" --first4 "$first4" --new2 "$new2" --new4 "$new4"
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

第 5 节直接使用仓库中的 `taxi-pilot/pilot.sql.gz`。如需从原始行程重新生成同一份样本，先确认第 3.3 节的 Parquet 校验通过，再在该仓库内创建 Python 环境并执行：

```bash
cd "$HOME/taxi-repro"
sudo apt install -y python3-venv
python3 -m venv .venv-sample
.venv-sample/bin/python -m pip install pyarrow==20.0.0
.venv-sample/bin/python taxi-pilot/make_sample.py data/yellow_tripdata_2024-01.parquet
```

预期输出包含 `source_rows=2964624 pilot_rows=98821 query_matches=1076`。该步骤会重建本地 `taxi-pilot/pilot.sql.gz`，随后检查 gzip 解压后的 SQL 内容哈希：

```bash
gzip -dc taxi-pilot/pilot.sql.gz | sha256sum
```

预期为：

```text
893e224e0e9614b0a3825025ba1e24187a0e896e41e7cb736db6a8bab48872f4
```

## 7. 查看仓库证据与本机测量结果

所有路径以 `$HOME/taxi-repro` 为基准。`evidence/results/` 是克隆时获得的作者证据；`results/` 在本机执行实验后生成。可运行以下命令查看已有文件：

```bash
cd "$HOME/taxi-repro"
find evidence/results -maxdepth 2 -type f | head -n 20
find results -maxdepth 2 -type f | head -n 20
```

第二条 find 命令在第 5 节运行后使用。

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
| 找不到 reproduce.sh | 执行 `cd "$HOME/taxi-repro"` 和 `ls`，进入第 3 节克隆的仓库根目录 |
| Git LFS 文件缺失或校验失败 | 在仓库根目录执行 `git lfs install`、`git lfs pull` 和第 3.3 节校验，确认能够连接 GitHub 的 LFS 服务 |
| Docker 无法连接服务 | 执行 `sudo systemctl start docker`，再检查 `sudo docker version` |
| Compose 不识别 !override | 检查 `sudo docker compose version`，使用原实验版本或支持该语法的版本 |
| Expected 2/4 online/available vCPUs | 检查 `nproc`、`lscpu`，正常关机修改 VMware 核数后再启动 |
| Expected the ext4 disk instance | 用 `findmnt -T "$PWD" -o TARGET,SOURCE,FSTYPE` 检查，项目应放在 Ubuntu ext4 上 |
| MySQL 健康检查超时 | 查看下面的容器日志和磁盘空间，处理初始化错误后重跑 |
| 样本哈希或计数校验失败 | 重做第 3.3 节校验并核对样本版本，保留报错和已有记录进行定位 |
| 与报告耗时不一致 | 核对环境、正确性和执行计划，再比较本机同批对照；宿主机与调度会影响绝对性能 |

MySQL 日志检查命令：

```bash
cd "$HOME/taxi-repro"
sudo docker compose -f compose.disk.yaml logs --tail 80 db
```

## 9. AI 辅助及交付说明

Codex 用于辅助编写脚本、复核测量结果和整理报告草稿。实际性能测量在作者的 Ubuntu 虚拟机上执行，逐请求结果已提交到仓库的 `evidence/results/`。接收者使用仓库中的确定性代码、指定版本的 MySQL 和 Python 依赖进行复现，无需调用 AI 模型或配置 API 密钥。

实验材料通过 GitHub 仓库提交，PDF 报告位于仓库根目录的 `MySQL出租车查询优化研究报告.pdf`。源码、配置、驱动许可证、原始数据和作者实测证据均按第 1 节的结构保存在仓库中。接收者运行第 5 节后，在本地生成 `mysql-root-password`、`var/mysql-disk/` 和 `results/`；这些路径由 .gitignore 排除，用于本机继续实验与分析。
