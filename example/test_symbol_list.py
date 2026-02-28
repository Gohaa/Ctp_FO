#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
使用 Config.symbol_mapping 中的 OptionContractInfo，
根据标的期货 ag2606 获取其期权合约列表及期权行情信息。

功能说明：
- 读取当前目录下的 config.ini 完成行情连接和登录
- 参考test_future_ag2609.py先订阅标的期货 ag2606，获取一个最新价作为期权定价的参考价格
- 调用 Config.symbol_mapping 获取 ag2606 对应的期权列表
- 打印每个期权的价格、涨跌幅、成交量、持仓量、成交额、更新时间
- 同时将期权列表保存为 JSON 文件，文件名形如：ag2606_期权列表_YYYYMMDD_HHMMSS.json
"""

import sys
import os
import time
import json
import logging
from datetime import datetime

# 添加项目根目录到 sys.path（example 在项目根下，需向上一级）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ctypes
from Ctp_Wra.quote_ctp import Quote
from Ctp_Wra.structs import (
    CThostFtdcDepthMarketDataField,
    CThostFtdcRspInfoField,
    CThostFtdcReqUserLoginField,
    CThostFtdcUserLogoutField,
)
from Config.symbol_mapping import OptionContractInfo, get_contract_exchange


class FgOptionQuoteEnv:
    """
    为 OptionContractInfo 提供期权行情环境的适配类。

    满足 OptionContractInfo 的依赖：
    - 属性：quote_logined
    - 方法：subscribe_option_market_data(symbol: str) -> bool
    - 方法：unsubscribe_option_market_data(symbol: str) -> bool
    - 方法：get_market_tick(symbol: str) -> Tick 或 None
    """

    def __init__(self, underlying_contract: str = "ag2606"):
        self.underlying_contract = underlying_contract  # 标的期货合约代码（不带交易所）

        # CTP 行情相关
        self.quote = Quote()
        self.quote_connected = False
        self.quote_logined = False

        # 账号配置
        self.front_quote = ""
        self.broker = ""
        self.investor_id = ""
        self.password = ""

        # 行情缓存：key 为合约代码（统一大写）
        self._ticks = {}  # type: dict[str, CThostFtdcDepthMarketDataField]
        self.underlying_tick = None  # 最新的标的期货行情
        self._quote_req_id = 0

        # 读取配置并覆写回调
        self._load_config()
        self._override_callbacks()

    # ========= 配置与回调 =========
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

    def _override_callbacks(self) -> None:
        """重写 Quote 的回调，接收行情并写入本地缓存"""
        self.quote.OnFrontConnected = self.on_quote_connected
        self.quote.OnFrontDisconnected = self.on_quote_disconnected
        self.quote.OnRspUserLogin = self.on_quote_login
        self.quote.OnRspSubMarketData = self.on_subscribe_market_data
        self.quote.OnRtnDepthMarketData = self.on_market_data
        self.quote.OnRspError = self.on_quote_error

    # ========= CTP 回调 =========
    def on_quote_connected(self) -> None:
        print("=== 行情服务器连接成功 ===")
        self.quote_connected = True
        # 底层 Quote.ReqUserLogin 需要 CThostFtdcReqUserLoginField 和 nRequestID
        f = CThostFtdcReqUserLoginField()
        f.BrokerID = bytes(self.broker, encoding="ascii")
        f.UserID = bytes(self.investor_id, encoding="ascii")
        f.Password = bytes(self.password, encoding="ascii")
        f.UserProductInfo = bytes("@hf", encoding="ascii")
        self._quote_req_id += 1
        self.quote.ReqUserLogin(f, self._quote_req_id)

    def on_quote_disconnected(self, nReason: int) -> None:
        print(f"=== 行情服务器断开连接 === 原因: {nReason}")
        self.quote_connected = False
        self.quote_logined = False

    def on_quote_login(
        self,
        pRspUserLogin,
        pRspInfo: CThostFtdcRspInfoField,
        nRequestID: int,
        bIsLast: bool,
    ) -> None:
        """行情登录响应，登录成功后先订阅标的期货 ag2606"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, "ErrorID") else getattr(pRspInfo, "ErrorID", 0)
        if error_id == 0:
            print("=== 行情服务器登录成功 ===")
            self.quote_logined = True
            # 订阅标的期货合约（底层需要 c_char_p 数组和数量）
            time.sleep(1)
            arr = (ctypes.c_char_p * 1)(bytes(self.underlying_contract, encoding="ascii"))
            self.quote.SubscribeMarketData(arr, 1)
            print(f"=== 已订阅标的期货合约: {self.underlying_contract} ===")
        else:
            error_msg = (
                pRspInfo.getErrorMsg()
                if hasattr(pRspInfo, "getErrorMsg")
                else str(getattr(pRspInfo, "ErrorMsg", ""))
            )
            print(f"=== 行情服务器登录失败 === 错误ID: {error_id}, 错误信息: {error_msg}")

    def on_subscribe_market_data(
        self,
        pSpecificInstrument,
        pRspInfo: CThostFtdcRspInfoField,
        nRequestID: int,
        bIsLast: bool,
    ) -> None:
        """订阅市场数据响应（期货和期权统一处理）"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, "ErrorID") else getattr(pRspInfo, "ErrorID", 0)
        if error_id == 0:
            instrument_id = (
                pSpecificInstrument.getInstrumentID()
                if hasattr(pSpecificInstrument, "getInstrumentID")
                else str(getattr(pSpecificInstrument, "InstrumentID", b"")).strip()
            )
            print(f"=== 订阅市场数据成功 === 合约: {instrument_id}")
        else:
            error_msg = (
                pRspInfo.getErrorMsg()
                if hasattr(pRspInfo, "getErrorMsg")
                else str(getattr(pRspInfo, "ErrorMsg", ""))
            )
            print(f"=== 订阅市场数据失败 === 错误ID: {error_id}, 错误信息: {error_msg}")

    def on_market_data(self, pDepthMarketData: CThostFtdcDepthMarketDataField) -> None:
        """接收所有合约（期货 + 期权）的行情数据"""
        instrument_id = pDepthMarketData.getInstrumentID()
        key = instrument_id.upper()

        # 写入缓存
        self._ticks[key] = pDepthMarketData

        # 标的期货行情单独记录
        if instrument_id.lower() == self.underlying_contract.lower():
            self.underlying_tick = pDepthMarketData

            last_price = pDepthMarketData.getLastPrice()
            pre_settlement_price = pDepthMarketData.getPreSettlementPrice()
            volume = pDepthMarketData.getVolume()
            open_interest = pDepthMarketData.getOpenInterest()
            turnover = pDepthMarketData.getTurnover()
            update_time = pDepthMarketData.getUpdateTime()
            update_millisec = pDepthMarketData.getUpdateMillisec()

            if pre_settlement_price > 0 and last_price > 0:
                change_pct = (last_price / pre_settlement_price - 1) * 100
            else:
                change_pct = 0.0

            update_time_str = f"{update_time}.{update_millisec:03d}"

            print("\n" + "=" * 50)
            print(f"标的期货合约: {instrument_id}")
            print(f"最新价: {last_price}")
            print(f"涨跌幅: {change_pct:.2f}%")
            print(f"成交量: {volume}")
            print(f"持仓量: {open_interest}")
            print(f"成交额: {turnover}")
            print(f"更新时间: {update_time_str}")
            print("=" * 50 + "\n")

    def on_quote_error(
        self,
        pRspInfo: CThostFtdcRspInfoField,
        nRequestID: int,
        bIsLast: bool,
    ) -> None:
        """行情错误响应"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, "ErrorID") else getattr(pRspInfo, "ErrorID", 0)
        if error_id != 0:
            error_msg = (
                pRspInfo.getErrorMsg()
                if hasattr(pRspInfo, "getErrorMsg")
                else str(getattr(pRspInfo, "ErrorMsg", ""))
            )
            print(f"[错误] 行情错误 - 错误ID: {error_id}, 错误信息: {error_msg}, 请求ID: {nRequestID}")

    # ========= OptionContractInfo 期权适配接口 =========
    def subscribe_option_market_data(self, instrument_id: str) -> bool:
        """订阅期权合约行情"""
        if not self.quote_logined:
            logging.warning(f"[期权订阅] 行情未登录，无法订阅 {instrument_id}")
            return False
        try:
            arr = (ctypes.c_char_p * 1)(bytes(instrument_id, encoding="ascii"))
            self.quote.SubscribeMarketData(arr, 1)
            return True
        except Exception as e:
            logging.warning(f"[期权订阅] 订阅失败 {instrument_id}: {e}")
            return False

    def unsubscribe_option_market_data(self, instrument_id: str) -> bool:
        """取消订阅期权合约行情"""
        if not self.quote_logined:
            return False
        try:
            arr = (ctypes.c_char_p * 1)(bytes(instrument_id, encoding="ascii"))
            self.quote.UnSubscribeMarketData(arr, 1)
            return True
        except Exception as e:
            logging.warning(f"[期权退订] 取消订阅失败 {instrument_id}: {e}")
            return False

    def get_market_tick(self, instrument_id: str):
        """根据合约代码获取最新行情快照"""
        return self._ticks.get(instrument_id.upper())

    # ========= 运行流程 =========
    def run(self) -> None:
        """
        1. 初始化并连接行情服务器，登录并订阅 ag2606 期货
        2. 等待获取一次标的期货最新价
        3. 使用 OptionContractInfo 根据标的和价格获取期权列表
        4. 打印期权列表到日志文件
        """
        logging.info(f"[日志] FgOptionQuoteEnv 运行开始，标的期货: {self.underlying_contract}")

        print("=" * 60)
        print(f"开始获取 {self.underlying_contract} 对应的期权合约列表及行情信息")
        print("=" * 60)

        # 创建 API 与 SPI，并注册回调（底层 Quote 无 RegCB）
        self.quote.CreateApi()
        self.quote.CreateSpi()
        self.quote.RegisterSpi(self.quote.spi)
        self.quote.Init()

        # 注册行情前置地址
        self.quote.RegisterFront(self.front_quote)

        # 等待连接与登录
        print("等待连接行情服务器并登录...")
        time.sleep(3)

        # 最长等待 60 秒获取一次标的期货行情
        print(f"等待接收标的期货 {self.underlying_contract} 的行情数据（最多等待60秒）...")
        wait_start = time.time()
        while time.time() - wait_start < 60:
            if self.underlying_tick is not None and self.underlying_tick.getLastPrice() > 0:
                break
            time.sleep(1)

        if self.underlying_tick is None or self.underlying_tick.getLastPrice() <= 0:
            print(f"在限定时间内未能获取到标的期货 {self.underlying_contract} 的有效行情，程序结束。")
            self._shutdown()
            return

        # 使用标的期货最新价作为期权定价参考价格
        underlying_price = float(self.underlying_tick.getLastPrice())
        print(f"标的期货 {self.underlying_contract} 当前最新价: {underlying_price}")

        # 通过 symbol_mapping 自动识别交易所，并构造“交易所.合约”形式的标的代码
        exchange_code = get_contract_exchange(self.underlying_contract)
        if not exchange_code:
            # 如果 symbol_mapping 中没有找到映射，尽量不要中断流程，给出提示并使用一个兜底的默认值
            print(f"无法根据 symbol_mapping 为 {self.underlying_contract} 推断交易所代码，将默认使用 SHFE")
            exchange_code = "SHFE"
        underlying_symbol = f"{exchange_code}.{self.underlying_contract}"

        # 使用 OptionContractInfo 查询期权列表
        option_info = OptionContractInfo(self)
        options = option_info.query_options_by_underlying(underlying_symbol, underlying_price)

        # 对返回的期权列表做轻微清洗（避免时间字段为 bytes 导致 JSON 序列化问题）
        for item in options:
            update_time = item.get("update_time")
            if isinstance(update_time, bytes):
                try:
                    item["update_time"] = update_time.decode("utf-8", errors="ignore").strip()
                except Exception:
                    item["update_time"] = str(update_time)

        # 打印期权列表
        if not options:
            print("未获取到任何期权合约数据。")
        else:
            print(f"共获取到 {len(options)} 个期权合约：")
            for opt in options:
                print(
                    f"{opt['option_name']} | {opt['product_name']} | "
                    f"{opt['option_type']} | 价格: {opt['price']:.2f} | "
                    f"涨跌幅: {opt['change_pct']:.2f}% | "
                    f"成交量: {opt['volume']} | 持仓量: {opt['position']} | "
                    f"成交额: {opt['amount']:.2f} | 更新时间: {opt['update_time']}"
                )

        # 结束前关闭连接
        self._shutdown()

    def _shutdown(self) -> None:
        """登出并释放资源"""
        try:
            if self.quote_logined:
                f = CThostFtdcUserLogoutField()
                f.BrokerID = bytes(self.broker, encoding="ascii")
                f.UserID = bytes(self.investor_id, encoding="ascii")
                self._quote_req_id += 1
                self.quote.ReqUserLogout(f, self._quote_req_id)
                time.sleep(1)
        finally:
            try:
                self.quote.Release()
            except Exception:
                pass
            print("行情连接已释放，程序结束。")


if __name__ == "__main__":

	# 统一配置日志，将全部输出写入一个 report.log 文件
	project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
	log_dir = os.path.join(project_root, "log")
	os.makedirs(log_dir, exist_ok=True)
	log_path = os.path.join(log_dir, "report.log")

	root_logger = logging.getLogger()
	root_logger.setLevel(logging.INFO)
	# 关闭并移除之前的所有 handler，避免重复输出或句柄泄漏
	for handler in root_logger.handlers[:]:
		handler.close()
		root_logger.removeHandler(handler)

	formatter = logging.Formatter(
		"%(asctime)s - %(levelname)s - %(message)s",
		datefmt="%Y-%m-%d %H:%M:%S",
	)
	file_handler = logging.FileHandler(log_path, encoding="utf-8")
	file_handler.setFormatter(formatter)
	root_logger.addHandler(file_handler)

	# 同时保留控制台输出，方便你在终端观察
	console_handler = logging.StreamHandler(sys.stdout)
	console_handler.setFormatter(formatter)
	root_logger.addHandler(console_handler)

	logging.info("[日志] test_symbol_list 脚本启动")

	'''
	期货合约命名规则如下：
	依次测试多个标的期货：FG609，ag2606，AP605，jm2605，lc2605
	上海期货交易所（SHFE）合约命名规则：小写字母 + 年（2位）+ 月（2位），如："ag2606"
	郑州商品交易所（CZCE）合约命名规则：大写字母 + 年（1位）+ 月（2位），如："FG609", "AP605\"
	大连商品交易所（DCE）合约命名规则：小写字母 + 年（2位）+ 月（2位），如："jm2605"
	上海国际能源交易中心（INE）合约命名规则：小写字母 + 年（2位）+ 月（2位），如："sc2604"
	广州期货交易所（GFEX）合约命名规则：小写字母 + 年（2位）+ 月（2位），如："lc2605"

	期权合约命名规则如下：
	获取(SHFE,上期所)期权合约，名字类型为：ag2603P25000（看跌期权）和ag2603C25000（看涨期权）
	获取(CZCE,郑商所)期权合约，名字类型为：MA2605P2250（看跌期权）和MA2605C2250（看涨期权）
	获取(DCE,大商所)期权合约，名字类型为：lh2603-P-11200（看跌期权）和lh2603-C-11200（看涨期权）
	获取(INE,上海国际能源交易中心)期权合约，名字类型为：sc2603P450（看跌期权）和sc2603C450（看涨期权）
	获取(GFEX,广期所)期权合约，名字类型为：lc2603-P-146000（看跌期权）和lc2603-C-146000（看涨期权）
	获取(CFFEX,中金所)期权合约，名字类型为：HO2603-P-3000（看跌期权）和HO2603-C-3000（看涨期权）
	'''
	#underlying_list = ["AP605", "jm2605"]
	underlying_list = ["FG609", "ag2606", "lc2605"]
	for underlying in underlying_list:
		print("\n" + "#" * 60)
		print(f"开始测试标的期货 {underlying}")
		print("#" * 60 + "\n")
		env = FgOptionQuoteEnv(underlying_contract=underlying)
		env.run()
		# 各标的之间稍作停顿，避免前后输出混在一起
		time.sleep(2)
