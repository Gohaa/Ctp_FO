#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
测试(SHFE,上期所)获取ag2609P25000和ag2609C25000期权合约即时行情快照
测试(CZCE,郑商所)获取ma2609P2250和ma2609C2250期权合约即时行情快照
测试(DCE,大商所)获取lh2609-C-11200和lh2609-P-11200期权合约即时行情快照
测试(INE,上海国际能源交易中心)获取sc2609C450和sc2609P450期权合约即时行情快照
测试(GFEX,广期所)获取lc2609-C-14000和lc2609-P-14000期权合约即时行情快照
测试(CFFEX,中金所)获取HO2609-C-3000和HO2609-P-3000期权合约即时行情快照

获取数据：价格、涨跌幅、成交量、持仓量、成交额、更新时间
"""

import sys
import os
import time
import json
import ctypes
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

# 添加项目根目录到sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Ctp_Wra.quote_ctp import Quote
from Ctp_Wra.trade_ctp import Trade
from Ctp_Wra.structs import (
    CThostFtdcDepthMarketDataField,
    CThostFtdcRspInfoField,
    CThostFtdcReqUserLoginField,
    CThostFtdcUserLogoutField,
)


class OptionQuoteTest:
    """期权合约行情测试类"""
    
    def __init__(self):
        self.quote = Quote()
        self.trade = Trade()
        self.quote_logined = False
        self.trade_logined = False
        self.quote_connected = False
        self.trade_connected = False
        self.market_data = {}  # 改为字典，存储多个合约的数据
        self.found_contracts = set()  # 找到的正确合约代码集合
        self.snapshot_filepath = None  # 保存快照文件的路径
        self.all_contracts_received = False  # 标记是否所有合约都已收到数据
        self.show_waiting_logs = False  # 是否打印等待中的提示信息
        
        # 线程安全锁
        self.data_lock = threading.Lock()  # 保护market_data和found_contracts
        self.quote_lock = threading.Lock()  # 保护quote对象的订阅操作
        self._quote_req_id = 0
        self._trade_req_id = 0

        # 读取配置
        self.load_config()
        
        # 重写回调方法
        self.override_callbacks()

        # 待订阅的期权合约集合
        # 支持两种形式：
        # 1）dict: { "CZCE": ["ag2608P19000", ...] }
        # 2）list/tuple/set: ["ag2608P19000", ...]（不关心交易所）
        self.contracts_to_subscribe = {}

    def _ensure_contracts_dict(self):
        """确保 contracts_to_subscribe 为 dict 形式，便于后续统一处理"""
        if isinstance(self.contracts_to_subscribe, dict):
            return
        if isinstance(self.contracts_to_subscribe, (list, tuple, set)):
            # 不关心交易所时，统一归为 UNKNOWN 分组
            self.contracts_to_subscribe = {
                "UNKNOWN": list(self.contracts_to_subscribe)
            }
            return
        raise TypeError("contracts_to_subscribe 必须是 dict 或 list/tuple/set")
    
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

        self.front_quote = _normalize_front(server_cfg.get('market_front', ''))
        self.front_trade = _normalize_front(server_cfg.get('trade_front', ''))
        self.broker = str(server_cfg.get('broker', '')).strip()
        self.investor_id = str(account_cfg.get('investor_id', '')).strip()
        self.password = str(account_cfg.get('password', '')).strip()
        self.appid = str(server_cfg.get('appid', '')).strip()
        self.auth_code = str(server_cfg.get('auth_code', '')).strip()

        print(f"配置读取完成:")
        print(f"  行情服务器: {self.front_quote}")
        print(f"  交易服务器: {self.front_trade}")
        print(f"  经纪商: {self.broker}")
        print(f"  投资者ID: {self.investor_id}")
    
    def override_callbacks(self):
        """重写Quote和Trade类的回调方法"""
        # 重写行情回调
        self.quote.OnFrontConnected = self.on_quote_connected
        self.quote.OnFrontDisconnected = self.on_quote_disconnected
        self.quote.OnRspUserLogin = self.on_quote_login
        self.quote.OnRspSubMarketData = self.on_subscribe_market_data
        self.quote.OnRtnDepthMarketData = self.on_market_data
        self.quote.OnRspError = self.on_quote_error  # 添加错误回调
        
        # 重写交易回调
        self.trade.OnFrontConnected = self.on_trade_connected
        self.trade.OnFrontDisconnected = self.on_trade_disconnected
        self.trade.OnRspUserLogin = self.on_trade_login
        
        # 重写无用的回调，避免打印无用信息
        self.trade.OnRtnInstrumentStatus = self.on_instrument_status
        self.trade.OnErrRtnOrderInsert = self.on_err_rtn_order_insert
    
    def on_instrument_status(self, pInstrumentStatus):
        """合约状态回调（不打印）"""
        pass
    
    def on_err_rtn_order_insert(self, pInputOrder, pRspInfo):
        """报单录入错误回报（不打印）"""
        pass
    
    def on_quote_connected(self):
        """行情连接成功"""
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
    
    def on_quote_disconnected(self, nReason):
        """行情连接断开"""
        print(f"=== 行情服务器断开连接 === 原因: {nReason}")
        self.quote_connected = False
    
    def subscribe_contracts_thread(self, contracts):
        """多线程订阅合约的函数（不关心交易所，只按合约列表订阅）"""
        thread_id = threading.current_thread().ident
        print(f"[线程 {thread_id}] 开始订阅 {len(contracts)} 个合约")
        # 调试输出当前线程要订阅的合约列表
        print(f"======== {contracts}")
        
        for contract_code in contracts:
            try:
                # 使用锁保护quote对象的订阅操作
                with self.quote_lock:
                    print(f"[线程 {thread_id}] 订阅: {contract_code}")
                    # 底层 SubscribeMarketData 需要 (c_char_p 数组, 数量)
                    arr = (ctypes.c_char_p * 1)(bytes(contract_code, encoding="ascii"))
                    self.quote.SubscribeMarketData(arr, 1)
                    time.sleep(0.1)  # 稍微延迟，避免请求过快
            except Exception as e:
                print(f"[线程 {thread_id}] 订阅 {contract_code} 失败: {e}")
        
        print(f"[线程 {thread_id}] 完成订阅 {len(contracts)} 个合约")
    
    def on_quote_login(self, pRspUserLogin, pRspInfo, nRequestID, bIsLast):
        """行情登录响应"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, 'ErrorID') else getattr(pRspInfo, 'ErrorID', 0)
        if error_id == 0:
            print("=== 行情服务器登录成功 ===")
            self.quote_logined = True
            # 等待一下确保登录完成
            time.sleep(1)
            
            # 兼容 list/tuple 形式的 contracts_to_subscribe
            self._ensure_contracts_dict()

            # 使用多线程订阅所有期权合约（不再区分交易所，只使用合约列表）
            print(f"=== 开始使用多线程订阅所有期权合约 ===")
            
            # 汇总所有需要订阅的合约为一个扁平列表
            all_contracts = []
            for _, contracts in self.contracts_to_subscribe.items():
                all_contracts.extend(contracts)

            total_count = len(all_contracts)
            if total_count == 0:
                print("没有需要订阅的合约，直接返回。")
                return

            # 按合约数量简单切片成多个批次，多线程订阅；完全不需要交易所信息
            max_workers = min(4, total_count)  # 最多 4 个线程
            batch_size = (total_count + max_workers - 1) // max_workers
            batches = [all_contracts[i:i + batch_size] for i in range(0, total_count, batch_size)]

            print(f"总共需要订阅 {total_count} 个合约，使用 {len(batches)} 个线程（按合约数量均分）")
            
            with ThreadPoolExecutor(max_workers=len(batches)) as executor:
                futures = [executor.submit(self.subscribe_contracts_thread, batch) for batch in batches]
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Exception as e:
                        print(f"订阅任务执行出错: {e}")
            
            print(f"\n=== 多线程订阅完成，已尝试订阅 {total_count} 个期权合约 ===")
        else:
            error_msg = pRspInfo.getErrorMsg() if hasattr(pRspInfo, 'getErrorMsg') else str(pRspInfo.ErrorMsg)
            print(f"=== 行情服务器登录失败 === 错误ID: {error_id}, 错误信息: {error_msg}")
    
    def on_subscribe_market_data(self, pSpecificInstrument, pRspInfo, nRequestID, bIsLast):
        """订阅市场数据响应"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, 'ErrorID') else getattr(pRspInfo, 'ErrorID', 0)
        if error_id == 0:
            instrument_id = pSpecificInstrument.getInstrumentID() if hasattr(pSpecificInstrument, 'getInstrumentID') else str(pSpecificInstrument.InstrumentID)
            print(f"=== 订阅市场数据成功 === 合约: {instrument_id}")
        else:
            error_msg = pRspInfo.getErrorMsg() if hasattr(pRspInfo, 'getErrorMsg') else str(pRspInfo.ErrorMsg)
            print(f"=== 订阅市场数据失败 === 错误ID: {error_id}, 错误信息: {error_msg}")
    
    def on_market_data(self, pDepthMarketData: CThostFtdcDepthMarketDataField):
        """接收市场数据"""
        instrument_id = pDepthMarketData.getInstrumentID()
        
        # 兼容 list/tuple 形式的 contracts_to_subscribe
        self._ensure_contracts_dict()

        # 检查是否是我们要订阅的期权合约
        is_target_contract = False
        for exchange, contracts in self.contracts_to_subscribe.items():
            # 检查合约代码是否匹配（不区分大小写）
            for contract in contracts:
                if instrument_id.upper() == contract.upper():
                    is_target_contract = True
                    break
            if is_target_contract:
                break
        
        if is_target_contract:
            # 使用锁保护found_contracts的访问
            with self.data_lock:
                if instrument_id.upper() not in self.found_contracts:
                    self.found_contracts.add(instrument_id.upper())
                    print(f"[成功] 找到正确的期权合约代码: {instrument_id}")
            # 处理行情数据
            self.process_market_data(pDepthMarketData, instrument_id)
        # 其他合约数据不打印，避免无用信息
    
    def process_market_data(self, pDepthMarketData: CThostFtdcDepthMarketDataField, instrument_id: str):
        """处理市场数据"""
        
        # 提取数据
        last_price = pDepthMarketData.getLastPrice()
        pre_settlement_price = pDepthMarketData.getPreSettlementPrice()  # 昨结算价
        pre_close_price = pDepthMarketData.getPreClosePrice()  # 昨收盘价
        volume = pDepthMarketData.getVolume()
        open_interest = pDepthMarketData.getOpenInterest()
        turnover = pDepthMarketData.getTurnover()
        update_time = pDepthMarketData.getUpdateTime()
        update_millisec = pDepthMarketData.getUpdateMillisec()
        
        # 计算涨跌幅：使用公式 (现价 / 昨日结算价 - 1) * 100
        if pre_settlement_price > 0 and last_price > 0:
            change_pct = (last_price / pre_settlement_price - 1) * 100
        else:
            change_pct = 0.0
        
        # 格式化更新时间
        update_time_str = f"{update_time}.{update_millisec:03d}"
        
        # 使用锁保护market_data的访问
        with self.data_lock:
            # 保存数据到字典（按合约代码存储）
            self.market_data[instrument_id.upper()] = {
                '合约代码': instrument_id,
                '最新价': last_price,
                '昨结算价': pre_settlement_price,
                '昨收盘': pre_close_price,
                '涨跌幅(%)': round(change_pct, 2),
                '成交量': volume,
                '持仓量': open_interest,
                '成交额': turnover,
                '更新时间': update_time_str,
                '数据时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
            }
        
        # 打印数据
        print("\n" + "="*50)
        print(f"合约: {instrument_id}")
        print(f"最新价: {last_price}")
        print(f"涨跌幅: {change_pct:.2f}%")
        print(f"成交量: {volume}")
        print(f"持仓量: {open_interest}")
        print(f"成交额: {turnover}")
        print(f"更新时间: {update_time_str}")
        print("="*50 + "\n")
        
        # 每次收到数据更新时都保存（删除旧文件，保存新文件）
        # 这样可以确保即使部分合约没有数据，也能保存已收到的合约信息
        self.save_to_file()
    
    def on_trade_connected(self):
        """交易连接成功"""
        print("=== 交易服务器连接成功 ===")
        self.trade_connected = True
        # 底层 Trade.ReqUserLogin 需要 CThostFtdcReqUserLoginField 和 nRequestID
        f = CThostFtdcReqUserLoginField()
        f.BrokerID = bytes(self.broker, encoding="ascii")
        f.UserID = bytes(self.investor_id, encoding="ascii")
        f.Password = bytes(self.password, encoding="ascii")
        f.UserProductInfo = bytes(self.appid[:11] if len(self.appid) > 11 else self.appid, encoding="ascii")
        self._trade_req_id += 1
        self.trade.ReqUserLogin(f, self._trade_req_id)
    
    def on_trade_disconnected(self, nReason):
        """交易连接断开"""
        print(f"=== 交易服务器断开连接 === 原因: {nReason}")
        self.trade_connected = False
    
    def on_trade_login(self, pRspUserLogin, pRspInfo, nRequestID, bIsLast):
        """交易登录响应"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, 'ErrorID') else getattr(pRspInfo, 'ErrorID', 0)
        if error_id == 0:
            print("=== 交易服务器登录成功 ===")
            self.trade_logined = True
        else:
            error_msg = pRspInfo.getErrorMsg() if hasattr(pRspInfo, 'getErrorMsg') else str(pRspInfo.ErrorMsg)
            print(f"=== 交易服务器登录失败 === 错误ID: {error_id}, 错误信息: {error_msg}")
    
    def on_quote_error(self, pRspInfo, nRequestID, bIsLast):
        """行情错误响应"""
        error_id = pRspInfo.ErrorID if hasattr(pRspInfo, 'ErrorID') else getattr(pRspInfo, 'ErrorID', 0)
        if error_id != 0:
            error_msg = pRspInfo.getErrorMsg() if hasattr(pRspInfo, 'getErrorMsg') else str(pRspInfo.ErrorMsg)
            print(f"[错误] 行情错误 - 错误ID: {error_id}, 错误信息: {error_msg}, 请求ID: {nRequestID}")
    
    def check_all_contracts_received(self):
        """检查是否所有合约都已收到数据"""
        # 兼容 list/tuple 形式的 contracts_to_subscribe
        self._ensure_contracts_dict()
        # 计算所有需要订阅的合约总数（转换为大写用于比较）
        total_contracts = set()
        for contracts in self.contracts_to_subscribe.values():
            for contract in contracts:
                total_contracts.add(contract.upper())
        
        # 检查已收到的合约数量（market_data的key已经是uppercase）
        received_contracts = set(self.market_data.keys())
        
        # 如果所有合约都已收到数据
        if received_contracts == total_contracts:
            if not self.all_contracts_received:
                self.all_contracts_received = True
                print(f"\n[完成] 所有合约数据已收集完成！共 {len(received_contracts)} 个合约")
            return True
        
        return False
    
    def save_to_file(self):
        """保存所有合约数据到一个文件"""
        # 兼容 list/tuple 形式的 contracts_to_subscribe
        self._ensure_contracts_dict()
        # 使用锁保护market_data的访问
        with self.data_lock:
            # 创建market_data的副本，避免长时间持有锁
            market_data_copy = self.market_data.copy()
            found_contracts_copy = self.found_contracts.copy()
        
        if not market_data_copy:
            return
        
        # 计算所有应该订阅的合约总数（保持原始大小写格式）
        all_expected_contracts_original = []  # 保持原始格式的合约列表
        contract_upper_to_original = {}  # 大写格式到原始格式的映射
        contract_upper_to_exchange = {}  # 大写格式到交易所的映射
        for exchange, contracts in self.contracts_to_subscribe.items():
            for contract in contracts:
                contract_upper = contract.upper()
                all_expected_contracts_original.append(contract)  # 保存原始格式
                contract_upper_to_original[contract_upper] = contract  # 映射关系
                contract_upper_to_exchange[contract_upper] = exchange
        
        # 获取已收到数据的合约（转换为原始格式）
        received_contracts_original = []
        for contract_upper in market_data_copy.keys():
            original = contract_upper_to_original.get(contract_upper, contract_upper)
            received_contracts_original.append(original)
        
        # 获取未收到数据的合约（转换为原始格式）
        missing_contracts_upper = set(contract_upper_to_original.keys()) - set(market_data_copy.keys())
        missing_contracts_original = [contract_upper_to_original[c] for c in missing_contracts_upper]
        
        # 构建包含所有合约数据的结构
        snapshot_data = {
            '更新时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
            '预期合约总数': len(all_expected_contracts_original),
            '已收到数据合约数': len(market_data_copy),
            '未收到数据合约数': len(missing_contracts_original),
            '预期合约列表': sorted(all_expected_contracts_original),
            '已收到数据合约列表': sorted(received_contracts_original),
            '未收到数据合约列表': sorted(missing_contracts_original),
            '行情数据': {}
        }
        
        # 先添加所有已收到数据的合约（使用原始格式作为key）
        for contract_upper, data in market_data_copy.items():
            contract_original = contract_upper_to_original.get(contract_upper, contract_upper)
            exchange = contract_upper_to_exchange.get(contract_upper, 'UNKNOWN')
            snapshot_data['行情数据'][contract_original] = {
                '交易所': exchange,
                '状态': '已收到数据',
                **data
            }
        
        # 再添加所有未收到数据的合约（标记为未收到数据，使用原始格式作为key）
        for contract_upper in missing_contracts_upper:
            contract_original = contract_upper_to_original.get(contract_upper, contract_upper)
            exchange = contract_upper_to_exchange.get(contract_upper, 'UNKNOWN')
            snapshot_data['行情数据'][contract_original] = {
                '交易所': exchange,
                '状态': '未收到数据',
                '合约代码': contract_original,
                '说明': '该合约尚未收到行情数据，可能原因：合约不存在、已过期、不在交易时间或合约代码格式不正确'
            }
        
        # 保存为JSON文件
        filename = f"期权合约行情快照_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        self.snapshot_filepath = filename
        
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(snapshot_data, f, ensure_ascii=False, indent=2)
        
        received_count = len(market_data_copy)
        total_count = len(all_expected_contracts_original)
        print(f"行情快照已保存到: {filename}")
        print(f"  预期合约总数: {total_count} 个")
        print(f"  已收到数据: {received_count} 个")
        print(f"  未收到数据: {total_count - received_count} 个")
    
    def run(self):
        """运行测试"""
        # 兼容 list/tuple 形式的 contracts_to_subscribe
        self._ensure_contracts_dict()
        print("="*60)
        print("开始测试多个交易所的期权合约行情快照")
        print("="*60)
        print("\n测试的期权合约列表：")
        for exchange, contracts in self.contracts_to_subscribe.items():
            print(f"  [{exchange}]: {', '.join(contracts)}")
        print("="*60)
        
        # 创建API和SPI
        self.quote.CreateApi()
        self.quote.CreateSpi()
        self.quote.RegisterSpi(self.quote.spi)
        self.quote.Init()
        
        self.trade.CreateApi()
        self.trade.CreateSpi()
        self.trade.RegisterSpi(self.trade.spi)
        self.trade.Init()
        
        # 注册服务器地址
        self.quote.RegisterFront(self.front_quote)
        self.trade.RegisterFront(self.front_trade)
        
        # 等待连接和登录
        print("\n等待连接服务器...")
        time.sleep(3)
        
        # 等待接收数据（根据配置决定是否打印提示）
        if self.show_waiting_logs:
            print("\n等待接收行情数据...")
            print("提示：")
            print("  1. 程序已使用多线程订阅所有交易所的期权合约")
            print("  2. 每个交易所使用一个独立线程进行订阅")
            print("  3. 收到行情数据时会自动处理并保存")
            print("  4. 每次数据更新时，会删除旧文件并保存新文件")
            print("  5. JSON文件会包含所有预期合约的信息：")
            print("     - 已收到数据的合约：显示完整行情数据")
            print("     - 未收到数据的合约：标记为'未收到数据'状态")
            print("  6. 如果某些合约长时间没有数据，可能是：")
            print("     - 合约代码格式不正确")
            print("     - 合约不存在或已过期")
            print("     - 不在交易时间")
            print("\n按 Ctrl+C 退出")
        
        # 添加定时提示和统计信息
        last_print_time = time.time()
        try:
            while True:
                time.sleep(1)
                # 每10秒打印一次等待提示和统计信息
                current_time = time.time()
                if current_time - last_print_time >= 10 and self.show_waiting_logs:
                    # 使用锁保护访问
                    with self.data_lock:
                        received_count = len(self.market_data)
                        found_contracts_list = sorted(self.found_contracts)
                    total_count = sum(len(contracts) for contracts in self.contracts_to_subscribe.values())
                    print(f"[等待中] 已等待 {int(current_time - last_print_time)} 秒")
                    print(f"         已收到 {received_count}/{total_count} 个合约的行情数据")
                    if found_contracts_list:
                        print(f"         已找到的合约: {', '.join(found_contracts_list)}")
                    last_print_time = current_time
        except KeyboardInterrupt:
            print("\n正在退出...")
            # 最后保存一次所有数据
            with self.data_lock:
                has_data = len(self.market_data) > 0
            if has_data:
                print("\n正在保存最终行情快照...")
                self.save_to_file()
            # 打印最终统计
            with self.data_lock:
                received_count = len(self.market_data)
                market_data_keys = sorted(self.market_data.keys())
            total_count = sum(len(contracts) for contracts in self.contracts_to_subscribe.values())
            print(f"\n最终统计: 已收到 {received_count}/{total_count} 个合约的行情数据")
            if market_data_keys:
                print("已保存的合约:")
                for contract in market_data_keys:
                    print(f"  - {contract}")
            if self.snapshot_filepath:
                print(f"\n行情快照文件: {self.snapshot_filepath}")
            flogout = CThostFtdcUserLogoutField()
            flogout.BrokerID = bytes(self.broker, encoding="ascii")
            flogout.UserID = bytes(self.investor_id, encoding="ascii")
            self._quote_req_id += 1
            self._trade_req_id += 1
            self.quote.ReqUserLogout(flogout, self._quote_req_id)
            self.trade.ReqUserLogout(flogout, self._trade_req_id)
            time.sleep(1)
            self.quote.Release()
            self.trade.Release()
            print("退出完成")


if __name__ == "__main__":
    test = OptionQuoteTest()
    # 这里只需要填写期权合约代码列表，不需要手动指定交易所；
    # 内部会自动兼容 list 形式。
    test.contracts_to_subscribe = [
	#"ag2608P19000","ag2608P20000",
	#"FG605P1060","FG605C1080",
	#"AP605P9700","AP605C9800",
	#"CF605P15200","CF605C15400",
	#"jm2605-P-1080","jm2605-C-1080"
	#"jm2605-C-1080"
	#"i2605-P-740","i2605-C-750"
	"lc2605-P-176000","lc2605-C-178000"
    ]
    test.run()
