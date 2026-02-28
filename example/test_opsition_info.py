#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
获取账户信息脚本
获取数据：账户权益、账户可用资金、持仓合约、持仓市值、持仓合约方向、持仓合约数量、持仓合约涨跌幅、持仓合约盈亏金额
"""

import sys
import os
import time
import json
from datetime import datetime
from typing import Dict, Optional

# 添加项目根目录到sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Ctp_Wra.trade import CtpTrade
from Ctp_Wra.quote import CtpQuote
from Ctp_Wra.trade_ctp import Trade as CtpTradeLow
from Ctp_Wra.quote_ctp import Quote as CtpQuoteLow
from Ctp_Wra.structs_py import InfoField, PositionField, TradingAccount
from Ctp_Wra.enums import DirectType
from Ctp_Wra.datatype import TThostFtdcPosiDirectionType, THOST_TE_RESUME_TYPE
from Ctp_Wra.structs import (
    CThostFtdcReqUserLoginField,
    CThostFtdcRspUserLoginField,
    CThostFtdcRspInfoField,
    CThostFtdcTradingAccountField,
    CThostFtdcInvestorPositionField,
    CThostFtdcQryInvestorPositionField,
    CThostFtdcUserLogoutField,
)


class AccountInfoGetter:
    """账户信息获取类"""
    
    def __init__(self):
        # 使用CtpTrade类获取账户信息（参考get_account_info.py）
        self.trade = CtpTrade()
        # 使用底层Trade类查询持仓
        self.trade_low = CtpTradeLow()
        self._trade_low_req_id = 0  # 底层 Trade 请求 ID
        # 行情接口将在main中创建CustomCtpQuote
        self.quote = None
        
        # 状态标志
        self.trade_logined = False
        self.quote_logined = False
        self.account_queried = False
        self.position_queried = False
        self.market_data_received = False
        
        # 数据存储
        self.account: Optional[TradingAccount] = None
        self.positions: Dict[str, PositionField] = {}
        self.market_ticks: Dict[str, any] = {}  # 合约代码 -> Tick行情数据
        
        # 读取配置
        self.load_config()
        
        # 设置回调方法
        self.setup_callbacks()
        
        # 重写交易账户查询回调
        self.override_trade_callbacks()
    
    def load_config(self):
        """从 config.json 读取配置（优先项目根目录，因 example 在项目根下）"""
        base_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(base_dir)
        config_path = os.path.join(project_root, 'Config', 'config.json')
        if not os.path.exists(config_path):
            config_path = os.path.join(project_root, 'config.json')
        if not os.path.exists(config_path):
            config_path = os.path.join(base_dir, 'Config', 'config.json')
        if not os.path.exists(config_path):
            config_path = os.path.join(base_dir, 'config.json')

        with open(config_path, 'r', encoding='utf-8') as f:
            cfg = json.load(f)

        account_cfg = cfg.get('account', {})
        server_name = account_cfg.get('server_name', '7x24')
        server_cfg = cfg.get(server_name, {})

        def _normalize_front(addr: str) -> str:
            addr = str(addr or "").strip()
            if not addr:
                return addr
            if not addr.startswith("tcp://"):
                return "tcp://" + addr
            return addr

        self.front_trade = _normalize_front(server_cfg.get('trade_front', ''))
        self.front_quote = _normalize_front(server_cfg.get('market_front', ''))
        self.broker = str(server_cfg.get('broker', '')).strip()
        self.investor_id = str(account_cfg.get('investor_id', '')).strip()
        self.password = str(account_cfg.get('password', '')).strip()
        self.appid = str(server_cfg.get('appid', '')).strip()
        self.auth_code = str(server_cfg.get('auth_code', '')).strip()

        print(f"配置读取完成:")
        print(f"  交易服务器: {self.front_trade}")
        print(f"  行情服务器: {self.front_quote}")
        print(f"  经纪商: {self.broker}")
        print(f"  投资者ID: {self.investor_id}")
    
    def setup_callbacks(self):
        """设置回调方法"""
        # 交易回调（使用CtpTrade类）
        self.trade.OnConnected = self.on_trade_connected_ctp
        self.trade.OnUserLogin = self.on_trade_login_ctp
        # 禁用合约状态信息打印
        self.trade.OnInstrumentStatus = self.on_instrument_status
        
        # 行情回调（如果quote已创建）
        if self.quote:
            self.quote.OnConnected = self.on_quote_connected
            self.quote.OnDisConnected = self.on_quote_disconnected
            self.quote.OnUserLogin = self.on_quote_login
    
    def override_trade_callbacks(self):
        """重写交易账户查询回调（参考get_account_info.py）"""
        # 保存原始回调
        original_on_account = self.trade._OnRspQryAccount
        
        def on_account_wrapper(pTradingAccount, pRspInfo, nRequestID, bIsLast):
            """包装账户查询回调"""
            # 调用原始回调
            original_on_account(pTradingAccount, pRspInfo, nRequestID, bIsLast)
            # 如果是最后一条，设置标志
            if bIsLast:
                self.account_queried = True
        
        # 替换回调
        self.trade._OnRspQryAccount = on_account_wrapper
    
    def on_instrument_status(self, obj, inst: str, status):
        """合约状态回调（不打印任何信息）"""
        pass
    
    def on_trade_connected_ctp(self, obj):
        """交易连接成功（CtpTrade类回调，参考get_account_info.py）"""
        print("=== 交易服务器连接成功 ===")
        # 交易登录需要认证（参考get_account_info.py）
        self.trade.ReqUserLogin(
            user=self.investor_id,
            pwd=self.password,
            broker=self.broker,
            appid=self.appid,
            auth_code=self.auth_code
        )
    
    def on_trade_login_ctp(self, obj, info):
        """交易登录响应（CtpTrade类回调，参考get_account_info.py）"""
        if info.ErrorID == 0:
            print("=== 交易服务器登录成功 ===")
            self.trade_logined = True
            # 等待一下让系统完成初始化
            time.sleep(2)
            # 查询账户和持仓信息
            self.query_account_info()
        else:
            print(f"=== 交易服务器登录失败 === 错误ID: {info.ErrorID}, 错误信息: {info.ErrorMsg}")
    
    def on_trade_connected_low(self):
        """交易连接成功（底层Trade类回调，用于持仓查询）"""
        print("=== 持仓查询服务器连接成功 ===")
        # 底层 Trade.ReqUserLogin 需要 CThostFtdcReqUserLoginField 和 nRequestID
        f = CThostFtdcReqUserLoginField()
        f.BrokerID = bytes(self.broker, encoding="ascii")
        f.UserID = bytes(self.investor_id, encoding="ascii")
        f.Password = bytes(self.password, encoding="ascii")
        f.UserProductInfo = bytes("@hf", encoding="ascii")
        self._trade_low_req_id += 1
        self.trade_low.ReqUserLogin(f, self._trade_low_req_id)
    
    def on_trade_disconnected_low(self, nReason):
        """交易连接断开（底层Trade类回调）"""
        print(f"=== 持仓查询服务器断开连接 === 原因: {nReason}")
        self.trade_logined = False
    
    def on_trade_login_low(self, pRspUserLogin, pRspInfo, nRequestID, bIsLast):
        """交易登录响应（底层Trade类回调，用于持仓查询）"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, 'ErrorID') else getattr(pRspInfo, 'ErrorID', 0)
        if error_id == 0:
            print("=== 持仓查询服务器登录成功 ===")
            # 等待一下让系统完成初始化
            time.sleep(1)
            # 查询持仓信息
            self.query_position_info()
        else:
            error_msg = pRspInfo.getErrorMsg() if hasattr(pRspInfo, 'getErrorMsg') else str(pRspInfo.ErrorMsg)
            print(f"=== 持仓查询服务器登录失败 === 错误ID: {error_id}, 错误信息: {error_msg}")
    
    def on_quote_connected(self, obj):
        """行情连接成功"""
        print("=== 行情服务器连接成功 ===")
        # 登录行情服务器
        self.quote.ReqUserLogin(
            user=self.investor_id,
            pwd=self.password,
            broker=self.broker
        )
    
    def on_quote_disconnected(self, obj, reason):
        """行情连接断开"""
        print(f"=== 行情服务器断开连接 === 原因: {reason}")
        self.quote_logined = False
    
    def on_quote_login(self, obj, info: InfoField):
        """行情登录响应"""
        if info.ErrorID == 0:
            print("=== 行情服务器登录成功 ===")
            self.quote_logined = True
        else:
            print(f"=== 行情服务器登录失败 === 错误ID: {info.ErrorID}, 错误信息: {info.ErrorMsg}")
    
    def query_account_info(self):
        """查询账户信息（参考get_account_info.py）"""
        print("=== 开始查询账户信息 ===")
        # 使用 CtpTrade.ReqQryAccount() 查询（内部使用 self.trd）
        self.trade.ReqQryAccount()
        self.account = getattr(self.trade, 'account', None)
        if self.account:
            self.account_queried = True
            print(f"=== 账户查询完成 === 账户权益: {self.account.Fund:.2f}, 可用资金: {self.account.Available:.2f}")
        else:
            print("=== 账户查询完成，但账户信息为空 ===")
        
        # 查询持仓信息（使用底层Trade类）
        # 连接底层Trade类用于查询持仓
        self.connect_trade_low_for_position()
    
    def query_position_info(self):
        """查询持仓信息（使用底层Trade类）"""
        print("=== 开始查询持仓信息 ===")
        # 底层 Trade.ReqQryInvestorPosition 需要 CThostFtdcQryInvestorPositionField 和 nRequestID
        f = CThostFtdcQryInvestorPositionField()
        f.BrokerID = bytes(self.broker, encoding="ascii")
        f.InvestorID = bytes(self.investor_id, encoding="ascii")
        self._trade_low_req_id += 1
        self.trade_low.ReqQryInvestorPosition(f, self._trade_low_req_id)
    
    def connect_trade_low_for_position(self):
        """连接底层Trade类用于查询持仓"""
        # 检查是否已经初始化
        if hasattr(self.trade_low, 'api') and self.trade_low.api:
            # 已经初始化，直接查询
            if hasattr(self, 'trade_low_logined') and self.trade_low_logined:
                self.query_position_info()
            # 否则等待登录完成
            return
        
        print("=== 连接持仓查询服务器 ===")
        self.trade_low.CreateApi()
        self.trade_low.CreateSpi()
        self.trade_low.RegisterSpi(self.trade_low.spi)
        
        # 注册回调
        self.trade_low.OnFrontConnected = self.on_trade_connected_low
        self.trade_low.OnFrontDisconnected = self.on_trade_disconnected_low
        self.trade_low.OnRspUserLogin = self.on_trade_login_low
        self.trade_low.OnRspQryInvestorPosition = self.on_rsp_qry_position
        
        # 禁用不必要的回调打印
        def empty_callback(*args, **kwargs):
            pass
        self.trade_low.OnRtnInstrumentStatus = empty_callback
        self.trade_low.OnErrRtnOrderInsert = empty_callback
        self.trade_low.OnRspUserLogout = empty_callback
        
        # 连接（底层 Trade 无 RegCB，回调已通过上面赋值完成）
        self.trade_low.RegisterFront(self.front_trade)
        self.trade_low.SubscribePrivateTopic(THOST_TE_RESUME_TYPE.TERT_RESTART)
        self.trade_low.SubscribePublicTopic(THOST_TE_RESUME_TYPE.TERT_RESTART)
        self.trade_low.Init()
    
    def on_rsp_qry_position(self, pInvestorPosition: CThostFtdcInvestorPositionField, pRspInfo: CThostFtdcRspInfoField, nRequestID: int, bIsLast: bool):
        """查询持仓响应"""
        if pRspInfo.getErrorID() == 0 and pInvestorPosition.getInstrumentID() != '':
            key = '{0}_{1}'.format(
                pInvestorPosition.getInstrumentID(),
                'Buy' if pInvestorPosition.getPosiDirection() == TThostFtdcPosiDirectionType.THOST_FTDC_PD_Long else 'Sell'
            )
            
            if key not in self.positions:
                pf = PositionField()
                pf.InstrumentID = pInvestorPosition.getInstrumentID()
                pf.Direction = DirectType.Buy if pInvestorPosition.getPosiDirection() == TThostFtdcPosiDirectionType.THOST_FTDC_PD_Long else DirectType.Sell
                self.positions[key] = pf
            
            pf = self.positions[key]
            pf.Position = pInvestorPosition.getPosition()
            pf.TdPosition = pInvestorPosition.getTodayPosition()
            pf.YdPosition = pf.Position - pf.TdPosition
            pf.CloseProfit = pInvestorPosition.getCloseProfit()
            pf.PositionProfit = pInvestorPosition.getPositionProfit()
            pf.Commission = pInvestorPosition.getCommission()
            pf.Margin = pInvestorPosition.getUseMargin()
            
            # 计算持仓均价
            if pf.Position > 0:
                # 使用getOpenCost()方法获取开仓成本（参考ctp_struct.py:1870）
                open_cost = pInvestorPosition.getOpenCost() if hasattr(pInvestorPosition, 'getOpenCost') else pInvestorPosition.OpenCost
                if open_cost > 0:
                    # 需要从instruments获取合约乘数
                    instrument = self.trade.instruments.get(pf.InstrumentID) if hasattr(self.trade, 'instruments') else None
                    vm = instrument.VolumeMultiple if instrument else 1
                    if isinstance(vm, str):
                        try:
                            vm = int(vm)
                        except:
                            vm = 1
                    # 持仓均价 = 开仓成本 / (合约乘数 * 持仓数量)
                    pf.Price = open_cost / (vm if vm > 0 else 1) / pf.Position
                else:
                    # 如果开仓成本为0，设置持仓均价为0
                    pf.Price = 0.0
            
            if bIsLast:
                self.position_queried = True
                print(f"=== 持仓查询完成，共 {len(self.positions)} 个持仓 ===")
                # 标记底层Trade类已登录
                self.trade_low_logined = True
    
    def get_market_data_for_positions(self):
        """为持仓合约订阅行情数据"""
        if not self.quote_logined or not self.quote:
            print("行情服务器未登录，无法获取行情数据")
            return
        
        # 获取所有持仓合约
        instruments = set()
        for key, position in self.positions.items():
            if position.Position > 0:
                instruments.add(position.InstrumentID)
        
        if not instruments:
            print("没有持仓，无需订阅行情")
            return
        
        print(f"=== 订阅 {len(instruments)} 个合约的行情数据 ===")
        for instrument in instruments:
            self.quote.ReqSubscribeMarketData(instrument)
            time.sleep(0.1)  # 避免请求过快
    
    def on_market_data(self, obj, tick):
        """接收行情数据回调（需要重写CtpQuote的_OnRtnDepthMarketData）"""
        # 这个方法需要重写CtpQuote的内部方法，我们改用直接订阅的方式
        pass
    
    def calculate_position_value(self, position: PositionField, current_price: float) -> float:
        """计算持仓市值
        
        Args:
            position: 持仓信息
            current_price: 当前价格
            
        Returns:
            持仓市值
        """
        if position.Position <= 0 or current_price <= 0:
            return 0.0
        
        # 获取合约乘数
        instrument = self.trade.instruments.get(position.InstrumentID)
        if instrument:
            volume_multiple = instrument.VolumeMultiple
            if isinstance(volume_multiple, str):
                try:
                    volume_multiple = int(volume_multiple)
                except:
                    volume_multiple = 1
        else:
            volume_multiple = 1
        
        # 持仓市值 = 持仓数量 * 当前价格 * 合约乘数
        return position.Position * current_price * volume_multiple
    
    def calculate_change_pct(self, current_price: float, pre_settlement_price: float) -> float:
        """计算涨跌幅
        
        Args:
            current_price: 当前价格
            pre_settlement_price: 昨结算价
            
        Returns:
            涨跌幅（百分比）
        """
        if pre_settlement_price > 0 and current_price > 0:
            return (current_price / pre_settlement_price - 1) * 100
        return 0.0
    
    def collect_account_info(self) -> dict:
        """收集账户信息并整理成字典"""
        result = {
            '查询时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            '账户信息': {},
            '持仓信息': []
        }
        
        # 账户信息（从self.trade.account获取，参考get_account_info.py）
        if self.trade.account:
            account = self.trade.account
            result['账户信息'] = {
                '账户权益': round(account.Fund, 2),
                '账户可用资金': round(account.Available, 2),
                '持仓盈亏': round(account.PositionProfit, 2),
                '平仓盈亏': round(account.CloseProfit, 2),
                '手续费': round(account.Commission, 2),
                '保证金': round(account.CurrMargin, 2),
                '冻结资金': round(account.FrozenCash, 2),
                '风险度': round(account.Risk * 100, 2) if account.Risk > 0 else 0.0
            }
        elif self.account:
            # 兼容旧代码
            result['账户信息'] = {
                '账户权益': round(self.account.Fund, 2),
                '账户可用资金': round(self.account.Available, 2),
                '持仓盈亏': round(self.account.PositionProfit, 2),
                '平仓盈亏': round(self.account.CloseProfit, 2),
                '手续费': round(self.account.Commission, 2),
                '保证金': round(self.account.CurrMargin, 2),
                '冻结资金': round(self.account.FrozenCash, 2),
                '风险度': round(self.account.Risk * 100, 2) if self.account.Risk > 0 else 0.0
            }
        else:
            result['账户信息'] = {
                '账户权益': 0.0,
                '账户可用资金': 0.0,
                '持仓盈亏': 0.0,
                '平仓盈亏': 0.0,
                '手续费': 0.0,
                '保证金': 0.0,
                '冻结资金': 0.0,
                '风险度': 0.0
            }
        
        # 持仓信息
        for key, position in self.positions.items():
            if position.Position <= 0:
                continue
            
            # 获取行情数据
            tick = self.market_ticks.get(position.InstrumentID)
            current_price = 0.0
            change_pct = 0.0
            
            if tick:
                current_price = tick.LastPrice
                pre_settlement_price = tick.PreSettlementPrice
                if pre_settlement_price > 0:
                    change_pct = self.calculate_change_pct(current_price, pre_settlement_price)
            else:
                # 如果没有行情数据，使用持仓均价
                current_price = position.Price
            
            # 计算持仓市值
            position_value = self.calculate_position_value(position, current_price)
            
            # 获取合约信息
            instrument = self.trade.instruments.get(position.InstrumentID)
            volume_multiple = 1
            if instrument:
                volume_multiple = instrument.VolumeMultiple
                if isinstance(volume_multiple, str):
                    try:
                        volume_multiple = int(volume_multiple)
                    except:
                        volume_multiple = 1
            
            position_info = {
                '持仓合约': position.InstrumentID,
                '持仓合约方向': '多头' if position.Direction == DirectType.Buy else '空头',
                '持仓合约数量': position.Position,
                '持仓均价': round(position.Price, 2) if position.Price > 0 else 0.0,
                '当前价格': round(current_price, 2) if current_price > 0 else round(position.Price, 2) if position.Price > 0 else 0.0,
                '持仓市值': round(position_value, 2),
                '持仓合约涨跌幅(%)': round(change_pct, 2) if tick else 0.0,
                '持仓合约盈亏金额': round(position.PositionProfit, 2),
                '保证金': round(position.Margin, 2),
                '合约乘数': position.Position  # 显示持仓手数（用户要求）
            }
            
            result['持仓信息'].append(position_info)
        
        return result
    
    def save_to_file(self, data: dict):
        """保存数据到文件"""
        # 保存为JSON文件
        filename = f"账户信息_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        
        print(f"\n数据已保存到: {filename}")
        
        # 同时打印到控制台
        self.print_account_info(data)
    
    def print_account_info(self, data: dict):
        """打印账户信息"""
        print("\n" + "="*80)
        print("账户信息")
        print("="*80)
        print(f"查询时间: {data['查询时间']}")
        print("\n账户信息:")
        for key, value in data['账户信息'].items():
            print(f"  {key}: {value}")
        
        print(f"\n持仓信息 (共 {len(data['持仓信息'])} 个持仓):")
        if data['持仓信息']:
            for i, pos in enumerate(data['持仓信息'], 1):
                print(f"\n  持仓 {i}:")
                for key, value in pos.items():
                    print(f"    {key}: {value}")
        else:
            print("  无持仓")
        
        print("="*80 + "\n")
    
    def run(self):
        """运行主程序（参考get_account_info.py）"""
        print("="*80)
        print("开始获取账户信息")
        print("="*80)
        
        # 连接交易服务器（使用CtpTrade类，参考get_account_info.py）
        print("\n连接交易服务器...")
        self.trade.ReqConnect(self.front_trade)
        
        # 连接行情服务器
        if self.quote:
            print("\n连接行情服务器...")
            self.quote.ReqConnect(self.front_quote)
        else:
            print("\n行情接口未初始化，跳过行情服务器连接")
        
        # 等待登录完成
        print("\n等待登录完成...")
        max_wait_time = 30  # 最多等待30秒
        start_time = time.time()
        while not self.trade_logined and (time.time() - start_time) < max_wait_time:
            time.sleep(0.5)
        
        if not self.trade_logined:
            print("交易服务器登录超时，退出")
            return
        
        # query_account_info方法内部会等待账户查询完成，并触发持仓查询
        # 等待持仓查询完成
        print("\n等待持仓查询完成...")
        max_wait_time = 30
        start_time = time.time()
        while not self.position_queried and (time.time() - start_time) < max_wait_time:
            time.sleep(0.5)
        
        if not self.position_queried:
            print("警告: 持仓查询超时，可能持仓信息未获取")
        
        # 如果有持仓，获取行情数据
        if self.positions:
            print("\n获取持仓合约的行情数据...")
            # 等待行情服务器登录
            max_wait_time = 30
            start_time = time.time()
            while not self.quote_logined and (time.time() - start_time) < max_wait_time:
                time.sleep(0.5)
            
            if self.quote_logined:
                # 订阅行情
                self.get_market_data_for_positions()
                
                # 等待行情数据
                print("\n等待行情数据...")
                time.sleep(5)  # 等待行情数据推送
                
                # 从quote的inst_tick获取行情数据
                if hasattr(self.quote, 'inst_tick'):
                    for instrument_id, tick in self.quote.inst_tick.items():
                        # 直接使用tick数据
                        self.market_ticks[instrument_id] = tick
            else:
                print("行情服务器未登录，无法获取涨跌幅数据")
        
        # 收集并保存账户信息
        account_data = self.collect_account_info()
        self.save_to_file(account_data)
        
        # 清理资源
        print("\n清理资源...")
        time.sleep(1)
        try:
            if self.trade_logined:
                self.trade.ReqUserLogout()
                time.sleep(0.5)
        except Exception as e:
            print(f"退出登录时出错（可忽略）: {e}")
        
        try:
            if hasattr(self, 'trade_low_logined') and self.trade_low_logined:
                f = CThostFtdcUserLogoutField()
                f.BrokerID = bytes(self.broker, encoding="ascii")
                f.UserID = bytes(self.investor_id, encoding="ascii")
                self._trade_low_req_id += 1
                self.trade_low.ReqUserLogout(f, self._trade_low_req_id)
                time.sleep(0.5)
        except Exception as e:
            print(f"退出持仓查询登录时出错（可忽略）: {e}")
        
        try:
            if self.quote_logined and self.quote:
                self.quote.ReqUserLogout()
                time.sleep(0.5)
        except Exception as e:
            print(f"退出行情登录时出错（可忽略）: {e}")
        
        try:
            if hasattr(self, 'trade_low_logined') and self.trade_low_logined:
                self.trade_low.Release()
        except Exception as e:
            print(f"释放资源时出错（可忽略）: {e}")
        
        print("完成")


# 重写CtpQuote以获取行情数据
class CustomCtpQuote(CtpQuote):
    """自定义行情类，用于获取行情数据"""
    
    def __init__(self, account_info_getter):
        """初始化
        
        Args:
            account_info_getter: AccountInfoGetter实例，用于回调
        """
        super().__init__()
        self.account_info_getter = account_info_getter
    
    def OnTick(self, obj, tick):
        """接收行情数据回调"""
        # 保存行情数据到account_info_getter
        if hasattr(self.account_info_getter, 'market_ticks'):
            self.account_info_getter.market_ticks[tick.Instrument] = tick


if __name__ == "__main__":
    getter = AccountInfoGetter()
    # 使用自定义行情类
    getter.quote = CustomCtpQuote(getter)
    getter.market_ticks = {}  # 存储行情Tick数据
    
    # 重写行情回调
    getter.quote.OnConnected = getter.on_quote_connected
    getter.quote.OnDisConnected = getter.on_quote_disconnected
    getter.quote.OnUserLogin = getter.on_quote_login
    
    try:
        getter.run()
    except KeyboardInterrupt:
        print("\n用户中断，正在退出...")
        try:
            if getter.trade_logined:
                getter.trade.ReqUserLogout()
        except:
            pass
        try:
            if hasattr(getter, 'trade_low_logined') and getter.trade_low_logined:
                f = CThostFtdcUserLogoutField()
                f.BrokerID = bytes(getter.broker, encoding="ascii")
                f.UserID = bytes(getter.investor_id, encoding="ascii")
                getter._trade_low_req_id += 1
                getter.trade_low.ReqUserLogout(f, getter._trade_low_req_id)
        except:
            pass
        try:
            if getter.quote_logined and getter.quote:
                getter.quote.ReqUserLogout()
        except:
            pass
        print("退出完成")