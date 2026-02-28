#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
测试获取期货合约的即时行情快照。

支持合约示例：
- 上海期货交易所(SHFE): ag2606
- 郑州商品交易所(CZCE): FG609, AP605
- 大连商品交易所(DCE): jm2605
- 上海国际能源交易中心(INE): sc2604
- 广州期货交易所(GFEX): lc2605

注意：订阅合约与交易所要求一致，严格区分大小写（如郑商所 FG609 为大写）。

获取数据：最新、涨跌、涨幅、昨结、开盘、最高、最低、涨停、跌停、均价、总手、持仓、日增、成交额、买卖一档、更新时间。

若与交易软件数据不一致，可能原因：1) 行情源不同(如 SimNow 与实盘)；2) 订阅合约大小写不符(郑商所需大写如 FG605)；3) 数据有毫秒级延迟。
"""

import os
import sys
import json
import time

# 添加项目根目录到 sys.path（example 在项目根下，需向上一级）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Ctp_Wra.quote import CtpQuote


class FutureQuoteTest(CtpQuote):
    """期货合约行情测试类"""

    def __init__(self, contract: str = "ag2609"):
        super().__init__()
        # 订阅合约严格区分大小写，保留用户传入的写法
        self.contract = contract.strip()
        self._load_config()
        self._setup_callbacks()

    def _load_config(self) -> None:
        """从 Config/config.json 读取配置（优先项目根目录，因 example 在项目根下）"""
        base_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(base_dir)
        config_path = os.path.join(project_root, "Config", "config.json")
        if not os.path.exists(config_path):
            config_path = os.path.join(project_root, "config.json")
        if not os.path.exists(config_path):
            config_path = os.path.join(base_dir, "Config", "config.json")
        if not os.path.exists(config_path):
            config_path = os.path.join(base_dir, "config.json")

        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        account_cfg = cfg.get("account", {})
        server_name = account_cfg.get("server_name", "7x24")
        server_cfg = cfg.get(server_name, {})

        def _normalize_front(addr: str) -> str:
            addr = str(addr or "").strip()
            if not addr:
                return addr
            if not addr.startswith("tcp://"):
                return "tcp://" + addr
            return addr

        self.front_quote = _normalize_front(server_cfg.get("market_front", ""))
        self.broker = str(server_cfg.get("broker", "")).strip()
        self.investor_id = str(account_cfg.get("investor_id", "")).strip()
        self.password = str(account_cfg.get("password", "")).strip()

        print("配置读取完成:")
        print(f"  行情服务器: {self.front_quote}")
        print(f"  经纪商: {self.broker}")
        print(f"  投资者ID: {self.investor_id}")
        print(f"  订阅合约: {self.contract}")

    def _setup_callbacks(self) -> None:
        """设置回调"""
        self.OnConnected = self._on_connected
        self.OnUserLogin = self._on_login
        self.OnTick = self._on_tick

    def _on_connected(self, obj) -> None:
        """行情连接成功"""
        print("=== 行情服务器连接成功 ===")
        self.ReqUserLogin(self.investor_id, self.password, self.broker)

    def _on_login(self, obj, info) -> None:
        """行情登录响应"""
        if info.ErrorID == 0:
            print("=== 行情服务器登录成功 ===")
            time.sleep(1)
            self.ReqSubscribeMarketData([self.contract])
            print(f"=== 已订阅期货合约: {self.contract} ===")
        else:
            print(f"=== 行情服务器登录失败 === 错误ID: {info.ErrorID}, 错误信息: {info.ErrorMsg}")

    def _on_tick(self, obj, tick) -> None:
        """接收行情数据"""
        # 只处理订阅的合约
        inst = getattr(tick, "InstrumentID", "") or getattr(tick, "reserve1", "")
        if isinstance(inst, bytes):
            inst = inst.decode("utf-8", errors="ignore").strip()
        if str(inst).upper() != self.contract.upper():
            return

        last_price = tick.LastPrice
        pre_settlement = tick.PreSettlementPrice
        pre_open_interest = getattr(tick, "PreOpenInterest", 0)
        volume = tick.Volume
        open_interest = tick.OpenInterest
        turnover = tick.Turnover
        update_time = tick.UpdateTime
        update_millisec = getattr(tick, "UpdateMillisec", 0)

        # 涨跌(绝对值) = 最新 - 昨结
        change = last_price - pre_settlement if pre_settlement else 0
        if pre_settlement > 0 and last_price > 0:
            change_pct = (last_price / pre_settlement - 1) * 100
        else:
            change_pct = 0.0

        # 日增 = 持仓 - 昨持仓
        daily_oi_change = open_interest - pre_open_interest if pre_open_interest else 0

        update_time_str = f"{update_time}.{update_millisec:03d}"

        # 输出与交易软件一致的字段，便于对照
        print("\n" + "=" * 55)
        print(f"期货合约: {inst}  更新时间: {update_time_str}")
        print("-" * 55)
        print(f"  最新: {last_price}    涨跌: {change:+.0f}    涨幅: {change_pct:+.2f}%")
        print(f"  昨结: {pre_settlement}    开盘: {getattr(tick, 'OpenPrice', 0)}    最高: {getattr(tick, 'HighestPrice', 0)}    最低: {getattr(tick, 'LowestPrice', 0)}")
        print(f"  涨停: {getattr(tick, 'UpperLimitPrice', 0)}    跌停: {getattr(tick, 'LowerLimitPrice', 0)}    均价: {getattr(tick, 'AveragePrice', 0)}")
        print(f"  总手: {int(volume)}    持仓: {int(open_interest)}    日增: {int(daily_oi_change):+d}")
        print(f"  成交额: {turnover}")
        print(f"  买一: {getattr(tick, 'BidPrice1', 0)} x {getattr(tick, 'BidVolume1', 0)}    卖一: {getattr(tick, 'AskPrice1', 0)} x {getattr(tick, 'AskVolume1', 0)}")
        print("=" * 55 + "\n")

    def run(self) -> None:
        """运行测试"""
        print("=" * 60)
        print(f"开始测试期货合约 {self.contract} 行情快照")
        print("=" * 60)
        self.ReqConnect(self.front_quote)
        print("\n按 Ctrl+C 退出")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n正在退出...")
            self.ReqUserLogout()
            print("退出完成")


if __name__ == "__main__":
    # 可切换测试的期货合约
    # 上海期货交易所: ag2606
    # 郑州商品交易所: FG609, AP605
    # 大连商品交易所: jm2605
    # 上海国际能源交易中心: sc2604
    # 广州期货交易所: lc2605

    #test = FutureQuoteTest(contract="ag2606")
    test = FutureQuoteTest(contract="FG605")
    #test = FutureQuoteTest(contract="AP605")
    #test = FutureQuoteTest(contract="jm2605")
    #test = FutureQuoteTest(contract="sc2604")
    #test = FutureQuoteTest(contract="lc2605")
    test.run()
