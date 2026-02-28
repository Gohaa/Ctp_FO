# Ctp_FO

上期技术 CTP API 的 Python 封装，支持期货与期权行情、交易及回测。

## 特点

- **易使用**：Python 语言，结构清晰，注释完整，文档详尽
- **功能完整**：行情订阅、交易下单、账户查询、持仓管理、期权链遍历
- **支持回测**：基于 backtesting 框架的策略回测

## 环境要求

- Python 3.x
- CTP 动态库（需自行从期货公司或 SimNow 获取）

## 快速开始

### 1. 克隆项目

```bash
git clone https://github.com/your-username/Ctp_FO.git
cd Ctp_FO
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 配置

复制配置模板并填入账户信息：

```bash
copy Config\config.json.example Config\config.json   # Windows
# 或
cp Config/config.json.example Config/config.json     # Linux/macOS
```

## 配置说明

在 `Config/config.json` 中配置账户与服务器信息：

```json
{
  "account": {
    "investor_id": "您的资金账号",
    "password": "您的密码",
    "server_name": "7x24"
  },
  "7x24": {
    "trade_front": "tcp://182.254.243.31:40001",
    "market_front": "tcp://182.254.243.31:40011",
    "broker": "9999",
    "appid": "simnow_client_test",
    "auth_code": "0000000000000000"
  }
}
```

- `server_name` 可选：`first`、`second`、`third`、`7x24`（SimNow 7x24 环境）
- 实盘需替换为期货公司提供的交易/行情前置地址

## 案例

| 文件 | 说明 |
|------|------|
| `test_account_info.py` | 登录账户，获取账户信息 |
| `test_future_ag2609.py` | 订阅期货合约行情（支持 SHFE/CZCE/DCE/INE/GFEX） |
| `test_opsition_info.py` | 登录账户，获取账户持仓信息 |
| `test_record_ag2606p25000.py` | 订阅期权合约，获取期权合约具体信息 |
| `test_symbol_list.py` | 遍历期权上下 20 档，获取期权合约具体信息 |

运行示例（在项目根目录下）：

```bash
python example/test_account_info.py
python example/test_future_ag2609.py
```

## 项目结构

```
Ctp_FO/
├── Ctp_Wra/              # CTP 封装核心
│   ├── quote.py          # 行情接口
│   ├── quote_ctp.py      # 行情 CTP 实现
│   ├── trade.py          # 交易接口
│   ├── trade_ctp.py      # 交易 CTP 实现
│   ├── structs.py        # 数据结构
│   ├── enums.py          # 枚举定义
│   └── datatype.py       # 数据类型
├── Config/               # 配置
│   ├── config.json       # 主配置（账户、服务器，需从 config.json.example 复制）
│   ├── config.json.example  # 配置模板
│   ├── symbol.json       # 合约映射
│   ├── symbol_mapping.py # 合约映射逻辑
│   └── Strike_Tier.json  # 期权行权价档位
├── example/              # 示例脚本
│   ├── test_account_info.py
│   ├── test_future_ag2609.py
│   ├── test_opsition_info.py
│   ├── test_record_ag2606p25000.py
│   └── test_symbol_list.py
├── Backtest/             # 回测模块
│   └── Backtest.py       # 双均线策略回测示例
├── log/                  # 日志目录
└── Readme.md
```

## 注意事项

- 订阅合约时需与交易所要求一致，**严格区分大小写**（如郑商所 `FG609` 为大写）
- SimNow 为模拟环境，实盘需使用期货公司提供的 CTP 库与前置地址
- 回测数据需放在 `data/bar_csv/` 下，按时间周期与合约组织
- **请勿将 `Config/config.json` 提交至版本库**，该文件包含账户密码等敏感信息

## 许可证

本项目采用 [MIT License](LICENSE) 开源协议。

## 贡献

欢迎提交 Issue 和 Pull Request。如有问题或建议，请通过 GitHub Issues 反馈。
