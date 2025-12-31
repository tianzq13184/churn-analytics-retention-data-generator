# 快速开始指南

## 问题：找不到数据文件

如果你看到错误：
```
Error: No user_monthly files found in output/s3/user_monthly
```

**原因**：数据还没有生成。

**解决方案**：先运行数据生成脚本。

---

## 步骤 1: 安装依赖

```bash
cd synthetic_data_generator
pip install -r requirements.txt
```

---

## 步骤 2: 生成数据（跳过 MySQL）

```bash
# 使用 demo 配置生成数据（只生成 S3/Parquet 文件，跳过 MySQL）
python run_pipeline.py --config configs/demo.yaml --seed 42 --skip-mysql
```

**预计运行时间**：10-15 分钟（120K 用户，15 个月）

**输出位置**：`./output/s3/`

---

## 步骤 3: 运行 Sanity-Check

```bash
python scripts/sanity_check.py --data-dir ./output/s3 --config configs/demo.yaml
```

---

## 步骤 4: 估算数据量（可选）

```bash
python scripts/estimate_size.py --config configs/demo.yaml
```

---

## 常见问题

### Q1: 缺少依赖包

如果遇到 `ModuleNotFoundError: No module named 'dateutil'`：

```bash
pip install python-dateutil pytz
```

### Q2: 数据生成失败

检查：
1. 配置文件路径是否正确：`configs/demo.yaml`
2. Python 版本是否 >= 3.10
3. 所有依赖是否已安装

### Q3: 内存不足

如果数据量太大导致内存不足，可以：
1. 减少 `total_users`（在 `configs/demo.yaml` 中）
2. 减少 `target_time_range_months`

---

## 完整命令示例

```bash
# 1. 进入项目目录
cd synthetic_data_generator

# 2. 激活虚拟环境（如果使用）
source venv/bin/activate  # Linux/Mac
# 或
venv\Scripts\activate  # Windows

# 3. 安装依赖
pip install -r requirements.txt

# 4. 生成数据
python run_pipeline.py --config configs/demo.yaml --seed 42 --skip-mysql

# 5. 检查数据
python scripts/sanity_check.py --data-dir ./output/s3 --config configs/demo.yaml
```

---

## 输出结构

生成成功后，你会看到：

```
output/
└── s3/
    ├── user_monthly/
    │   └── month=2024-01/
    │       └── part-00000.parquet
    ├── subscription_monthly/
    ├── billing_events/
    └── ...
```




