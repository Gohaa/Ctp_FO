#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
合约名称映射与期权合约信息查询模块

一、合约映射：从 symbol.json 加载合约代码到中文名称的映射，以及交易所推断。
二、期权合约信息查询（OptionContractInfo）：
    - 根据标的合约和价格从 Strike_Tier.json 只读获取行权价挡位
    - 根据挡位取整、验证并查询期权列表
    - 各交易所期权命名规则：SHFE/CZCE/INE 为 合约+P/C+行权价，DCE/GFEX/CFFEX 为 合约-P/C-行权价
"""

import os
import sys
import json
import string
import time
import re
import logging
from datetime import datetime
from typing import Dict, List, Any

# 添加项目根目录到路径
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.append(PROJECT_ROOT)

_symbol_mapping = None  # 合约名称映射表缓存

def load_symbol_mapping():
    """加载合约代码到中文名称的映射"""
    global _symbol_mapping
    if _symbol_mapping is not None:
        return _symbol_mapping
    
    _symbol_mapping = {}
    # 优先 data/symbol.json，其次 Config/symbol.json（与本模块同目录），最后 py_ctp/symbol.json
    primary_path = os.path.join(PROJECT_ROOT, 'data', 'symbol.json')
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_symbol_path = os.path.join(config_dir, 'symbol.json')
    fallback_path = os.path.join(PROJECT_ROOT, 'py_ctp', 'symbol.json')
    if os.path.exists(primary_path):
        symbol_file = primary_path
    elif os.path.exists(config_symbol_path):
        symbol_file = config_symbol_path
    elif os.path.exists(fallback_path):
        symbol_file = fallback_path
    else:
        logging.warning(f"未找到 symbol.json，预计路径: {primary_path} 或 {config_symbol_path}")
        return _symbol_mapping
    try:
        if os.path.exists(symbol_file):
            with open(symbol_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                contract_no = data.get('ContractNo', {})
                for key, value in contract_no.items():
                    _symbol_mapping[key] = value
    except Exception as e:
        logging.warning(f"加载合约名称映射失败: {e}")
    
    return _symbol_mapping

def get_contract_chinese_name(symbol: str) -> str:
    """获取合约的中文名称
    
    Args:
        symbol: 合约代码，格式如 SHFE.rb2605 或 rb2605
    
    Returns:
        中文名称，如果找不到则返回品种代码
    """
    if not symbol:
        return '-'
    
    mapping = load_symbol_mapping()
    
    # 提取交易所和品种代码
    if '.' in symbol:
        exchange_code, contract_code = symbol.split('.', 1)
        variety = contract_code.rstrip(string.digits).upper()
        key = f"{exchange_code}.{variety}"
    else:
        variety = symbol.rstrip(string.digits).upper()
        # 尝试匹配交易所
        for exchange in ['SHFE', 'DCE', 'CZCE', 'CFFEX', 'INE', 'GFEX']:
            key = f"{exchange}.{variety}"
            if key in mapping:
                return mapping[key]
        return variety
    
    return mapping.get(key, variety)

def get_contract_exchange(symbol: str) -> str:
    """根据合约代码推断交易所代码

    支持两种输入形式：
    - 带交易所前缀：SHFE.ag2606 -> 返回 SHFE
    - 不带交易所前缀：ag2606 -> 通过 symbol.json 中的键 (EXCHANGE.VARIETY) 反推
    """
    if not symbol:
        return ''

    # 已经带有交易所前缀的情况，直接解析
    if '.' in symbol:
        exchange_code, _ = symbol.split('.', 1)
        return exchange_code.upper()

    mapping = load_symbol_mapping()

    # 提取品种代码（去掉数字），例如 ag2606 -> AG
    variety = symbol.rstrip(string.digits).upper()

    # 根据 symbol.json 中是否存在 EXCHANGE.VARIETY 这一键来反推交易所
    for exchange in ['SHFE', 'DCE', 'CZCE', 'CFFEX', 'INE', 'GFEX']:
        key = f"{exchange}.{variety}"
        if key in mapping:
            return exchange

    # 如果无法从映射中推断交易所，返回空字符串并给出日志提示
    logging.warning(f"无法从 symbol.json 中根据合约 {symbol} 推断交易所代码")
    return ''

def get_exchange_name(exchange_code: str) -> str:
    """获取交易所中文名称"""
    symbol_file = os.path.join(PROJECT_ROOT, 'data', 'symbol.json')
    try:
        if os.path.exists(symbol_file):
            with open(symbol_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                exchange_code_map = data.get('Exchange_Code', {})
                return exchange_code_map.get(exchange_code, exchange_code)
    except Exception as e:
        logging.warning(f"获取交易所名称失败: {e}")
    
    return exchange_code


class OptionContractInfo:
    """期权合约信息查询类

    这里只依赖一个已经建立好连接的 ctp 对象，不在本文件里做登录或连接管理。
    """

    def __init__(self, ctp_connection: Any):
        # ctp_connection 可以是任意实现了以下接口的对象：
        # - 属性：quote_logined
        # - 方法：subscribe_option_market_data(symbol: str) -> bool
        # - 方法：unsubscribe_option_market_data(symbol: str) -> bool
        # - 方法：get_market_tick(symbol: str) -> Tick 或 None
        self.ctp = ctp_connection
        self._strike_tier_config = None
        self._subscribed_options = set()  # 跟踪当前订阅的期权合约
        self._current_underlying = None  # 当前查询的标的合约

    def _load_strike_tier_config(self) -> Dict:
        """加载行权价挡位配置"""
        if self._strike_tier_config is not None:
            return self._strike_tier_config

        # 挡位配置文件与本模块位于同一目录：Config/Strike_Tier.json
        config_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Strike_Tier.json')

        try:
            if os.path.exists(config_file):
                with open(config_file, 'r', encoding='utf-8') as f:
                    self._strike_tier_config = json.load(f)
            else:
                logging.warning(f"[期权查询] 挡位配置文件不存在: {config_file}")
                self._strike_tier_config = {}
        except Exception as e:
            logging.error(f"[期权查询] 加载挡位配置失败: {e}")
            self._strike_tier_config = {}

        return self._strike_tier_config

    def _get_strike_interval(self, underlying: str, price: float) -> tuple[int, bool]:
        """根据标的合约和价格获取行权价挡位

        优先使用合约特定的挡位配置，如果没有则使用通用配置

        Args:
            underlying: 标的合约代码，如 SHFE.ag2604
            price: 当前价格

        Returns:
            (行权价挡位, 是否从配置中获取)
        """
        config = self._load_strike_tier_config()

        # 首先检查是否有合约特定的挡位配置
        if 'contract_strikes' in config:
            # 提取合约品种名称（去掉数字）
            if '.' in underlying:
                exchange_code, contract_code = underlying.split('.', 1)
                variety = contract_code.rstrip(string.digits).upper()
                contract_key = f"{exchange_code}.{variety}"
            else:
                contract_code = underlying
                variety = contract_code.rstrip(string.digits).upper()
                # 尝试匹配交易所
                for ex in ['SHFE', 'DCE', 'CZCE', 'CFFEX', 'INE', 'GFEX']:
                    if contract_code.lower().startswith(ex.lower()):
                        exchange_code = ex
                        variety = contract_code[len(ex):].lstrip('.').rstrip(string.digits).upper()
                        contract_key = f"{exchange_code}.{variety}"
                        break
                else:
                    contract_key = None

            if contract_key and contract_key in config['contract_strikes']:
                contract_interval = config['contract_strikes'][contract_key]
                logging.info(f"[挡位查询] 使用合约特定挡位: {contract_key} = {contract_interval}")
                return contract_interval, True

        # 如果没有合约特定配置，使用通用配置
        # 提取交易所代码
        if '.' in underlying:
            exchange_code = underlying.split('.')[0].upper()
        else:
            exchange_code = ''
            for ex in ['SHFE', 'DCE', 'CZCE', 'CFFEX', 'INE', 'GFEX']:
                if underlying.lower().startswith(ex.lower()):
                    exchange_code = ex
                    break

        # 确定配置类型：CFFEX 或 COMMODITY
        config_key = None

        if exchange_code == 'CFFEX':
            config_key = 'CFFEX'
        else:
            # 检查是否在商品期货交易所列表中（从配置文件读取）
            commodity_config = config.get('COMMODITY', {})
            commodity_exchanges = commodity_config.get('exchanges', [])
            if exchange_code in commodity_exchanges:
                config_key = 'COMMODITY'

        if not config_key or config_key not in config:
            logging.warning(f"[期权查询] 未找到交易所 {exchange_code} 的挡位配置，使用默认挡位 10")
            return 10, False

        # 从配置文件读取挡位配置
        tier_config = config[config_key].get('strike_tiers', {})
        if not tier_config:
            logging.warning(f"[期权查询] 配置 {config_key} 中没有挡位配置，使用默认挡位 10")
            return 10, False

        # 根据价格区间确定挡位（完全从配置文件读取）
        price_int = int(price)

        # 根据配置类型确定价格区间判断逻辑
        if config_key == 'CFFEX':
            # 中金所股指期权（从配置文件读取价格区间和挡位）
            if price_int <= 2500:
                price_range_key = '≤2500'
            elif price_int <= 5000:
                price_range_key = '2500-5000'
            elif price_int <= 10000:
                price_range_key = '5000-10000'
            else:
                price_range_key = '>10000'
        else:
            # 商品期权（从配置文件读取价格区间和挡位）
            if price_int <= 3000:
                price_range_key = '≤3000'
            elif price_int <= 10000:
                price_range_key = '3000-10000'
            elif price_int <= 40000:
                price_range_key = '10000-40000'
            else:
                price_range_key = '>40000'

        # 从配置文件读取挡位值
        strike_interval = tier_config.get(price_range_key)
        if strike_interval is None:
            logging.warning(f"[期权查询] 配置 {config_key}.strike_tiers 中没有价格区间 {price_range_key} 的挡位配置，使用默认挡位 10")
            return 10, False

        return strike_interval, False

    def _round_to_strike_interval(self, price: float, strike_interval: int) -> int:
        """根据挡位取整到最近的挡位整数倍"""
        price_int = int(price)
        return (price_int // strike_interval) * strike_interval

    def _build_option_symbol(self, exchange_code: str, contract_code: str,
                             option_type: str, strike: int) -> str:
        """根据交易所代码构建期权合约名称"""
        exchange_code = exchange_code.upper()
        option_type = option_type.upper()

        if exchange_code in ['CZCE', 'CFFEX']:
            contract_code = contract_code.upper()

        if exchange_code in ['DCE', 'GFEX', 'CFFEX']:
            return f"{contract_code}-{option_type}-{strike}"
        else:
            return f"{contract_code}{option_type}{strike}"

    def _parse_option_type(self, option_name: str) -> tuple[str, str]:
        """从期权合约名称中解析期权类型"""
        upper_name = option_name.upper()

        if '-P-' in upper_name:
            return ('认沽', 'put')
        elif '-C-' in upper_name:
            return ('认购', 'call')
        else:
            c_index = upper_name.find('C')
            p_index = upper_name.find('P')

            if p_index > 0 and (c_index < 0 or p_index < c_index):
                after_p = upper_name[p_index + 1:].lstrip('-')
                if after_p and after_p[0].isdigit():
                    return ('认沽', 'put')

            if c_index > 0:
                after_c = upper_name[c_index + 1:].lstrip('-')
                if after_c and after_c[0].isdigit():
                    return ('认购', 'call')

            p_match = re.search(r'[A-Z0-9]+P\d+', upper_name)
            c_match = re.search(r'[A-Z0-9]+C\d+', upper_name)

            if p_match and (not c_match or p_match.start() < c_match.start()):
                return ('认沽', 'put')
            elif c_match:
                return ('认购', 'call')
            else:
                return ('-', '')

    def _verify_and_discover_strike_interval(self, exchange_code: str, contract_code: str,
                                             price: float, estimated_interval: int) -> int:
        """验证并发现真实的行权价挡位"""
        base_strike = self._round_to_strike_interval(price, estimated_interval)
        found_strikes = []
        max_steps = 40
        search_range = estimated_interval * max_steps

        logging.info(f"[挡位验证] 开始验证挡位，当前价格: {price}, 基准行权价: {base_strike}, 预估挡位: {estimated_interval}, 搜索范围: ±{search_range}")

        for step in range(0, max_steps + 1):
            test_strike = base_strike + step * estimated_interval
            if test_strike < price:
                continue

            call_symbol = self._build_option_symbol(exchange_code, contract_code, 'C', test_strike)

            if self.ctp.quote_logined:
                try:
                    self.ctp.subscribe_option_market_data(call_symbol)
                    time.sleep(0.02)
                except Exception:
                    pass

            call_tick = self.ctp.get_market_tick(call_symbol)

            if call_tick and call_tick.LastPrice > 0:
                if test_strike not in found_strikes:
                    found_strikes.append(test_strike)
                    if len(found_strikes) >= 3:
                        break

        for step in range(1, max_steps + 1):
            test_strike = base_strike - step * estimated_interval
            if test_strike < 1:
                break
            if test_strike >= price:
                continue

            put_symbol = self._build_option_symbol(exchange_code, contract_code, 'P', test_strike)

            if self.ctp.quote_logined:
                try:
                    self.ctp.subscribe_option_market_data(put_symbol)
                    time.sleep(0.02)
                except Exception:
                    pass

            put_tick = self.ctp.get_market_tick(put_symbol)

            if put_tick and put_tick.LastPrice > 0:
                if test_strike not in found_strikes:
                    found_strikes.append(test_strike)
                    if len(found_strikes) >= 6:
                        break

        if len(found_strikes) < 2:
            logging.warning(f"[挡位验证] 找到的期权数量不足（{len(found_strikes)}个），使用预估挡位: {estimated_interval}")
            return estimated_interval

        found_strikes.sort()
        intervals = []
        for i in range(len(found_strikes) - 1):
            diff = found_strikes[i + 1] - found_strikes[i]
            if diff > 0:
                intervals.append(diff)

        if not intervals:
            logging.warning(f"[挡位验证] 无法计算挡位差值，使用预估挡位: {estimated_interval}")
            return estimated_interval

        real_interval = min(intervals)

        if abs(real_interval - estimated_interval) > estimated_interval * 0.5:
            logging.info(f"[挡位验证] 发现真实挡位: {real_interval}，与预估挡位 {estimated_interval} 差异较大")
        else:
            logging.info(f"[挡位验证] 验证通过，真实挡位: {real_interval}，预估挡位: {estimated_interval}")

        return real_interval

    def _save_strike_interval_to_config(self, underlying: str, real_interval: int):
        """挡位配置为只读：仅从 Strike_Tier.json 读取，不写入或修改该文件。"""
        pass

    def query_options_by_underlying(self, underlying: str, price: float) -> List[Dict[str, Any]]:
        """根据标的合约和价格查询期权合约"""
        if not underlying or price <= 0:
            return []

        if self._current_underlying and self._current_underlying != underlying:
            self._unsubscribe_all_options()

        self._current_underlying = underlying

        if '.' in underlying:
            exchange_code = underlying.split('.')[0].upper()
            contract_code = underlying.split('.')[1].lower()
        else:
            exchange_code = ''
            contract_code = underlying.lower()
            for ex in ['SHFE', 'DCE', 'CZCE', 'CFFEX', 'INE', 'GFEX']:
                if contract_code.startswith(ex.lower()):
                    exchange_code = ex
                    contract_code = contract_code[len(ex):].lstrip('.')
                    break

        if not exchange_code:
            logging.warning(f"[期权查询] 无法确定交易所代码: {underlying}")
            return []

        chinese_name = get_contract_chinese_name(underlying)

        estimated_interval, is_from_config = self._get_strike_interval(underlying, price)
        logging.info(f"[期权查询] 标的合约: {underlying}, 价格: {price}, 挡位: {estimated_interval}, 是否从配置获取: {is_from_config}")

        if is_from_config:
            strike_interval = estimated_interval
            logging.info(f"[期权查询] 配置中有明确挡位: {strike_interval}，直接使用，跳过验证和搜索")
        else:
            real_interval = self._verify_and_discover_strike_interval(
                exchange_code, contract_code, price, estimated_interval
            )
            self._save_strike_interval_to_config(underlying, real_interval)
            strike_interval = real_interval
            logging.info(f"[期权查询] 通过验证发现真实挡位: {strike_interval}")

        base_strike = self._round_to_strike_interval(price, strike_interval)
        logging.info(f"[期权查询] 当前价格: {price}, 基准行权价: {base_strike}, 挡位: {strike_interval}")

        target_strikes = set()
        for offset in range(-20, 21):
            target_strike = base_strike + (offset * strike_interval)
            if target_strike >= 1:
                target_strikes.add(target_strike)

        all_found_options = {}
        option_type_map = {}
        new_subscribed_options = set()
        if self.ctp.quote_logined:
            subscribed_count = 0
            call_count = 0
            put_count = 0
            for strike in sorted(target_strikes):
                if strike < price:
                    put_symbol = self._build_option_symbol(exchange_code, contract_code, 'P', strike)
                    option_type_map[put_symbol.upper()] = ('认沽', 'put')
                    try:
                        if self.ctp.subscribe_option_market_data(put_symbol):
                            subscribed_count += 1
                            put_count += 1
                            new_subscribed_options.add(put_symbol.upper())
                        time.sleep(0.3)
                    except Exception as e:
                        logging.warning(f"[期权订阅] 订阅认沽合约失败 {put_symbol}: {e}")
                elif strike > price:
                    call_symbol = self._build_option_symbol(exchange_code, contract_code, 'C', strike)
                    option_type_map[call_symbol.upper()] = ('认购', 'call')
                    try:
                        if self.ctp.subscribe_option_market_data(call_symbol):
                            subscribed_count += 1
                            call_count += 1
                            new_subscribed_options.add(call_symbol.upper())
                        time.sleep(0.3)
                    except Exception as e:
                        logging.warning(f"[期权订阅] 订阅认购合约失败 {call_symbol}: {e}")
                else:
                    call_symbol = self._build_option_symbol(exchange_code, contract_code, 'C', strike)
                    put_symbol = self._build_option_symbol(exchange_code, contract_code, 'P', strike)
                    option_type_map[call_symbol.upper()] = ('认购', 'call')
                    option_type_map[put_symbol.upper()] = ('认沽', 'put')
                    try:
                        if self.ctp.subscribe_option_market_data(call_symbol):
                            subscribed_count += 1
                            call_count += 1
                            new_subscribed_options.add(call_symbol.upper())
                        if self.ctp.subscribe_option_market_data(put_symbol):
                            subscribed_count += 1
                            put_count += 1
                            new_subscribed_options.add(put_symbol.upper())
                        time.sleep(0.3)
                    except Exception as e:
                        logging.warning(f"[期权订阅] 订阅平值合约失败: {e}")

            self._subscribed_options = new_subscribed_options
            logging.info(f"[期权订阅] 共订阅 {subscribed_count} 个期权合约（认购: {call_count}, 认沽: {put_count}）")
            time.sleep(3)

        for strike in sorted(target_strikes):
            if strike < price:
                put_symbol = self._build_option_symbol(exchange_code, contract_code, 'P', strike)
                if put_symbol.upper() not in option_type_map:
                    option_type_map[put_symbol.upper()] = ('认沽', 'put')
                try:
                    put_tick = self.ctp.get_market_tick(put_symbol)
                    if put_tick:
                        all_found_options[put_symbol] = put_tick
                except Exception:
                    pass
            elif strike > price:
                call_symbol = self._build_option_symbol(exchange_code, contract_code, 'C', strike)
                if call_symbol.upper() not in option_type_map:
                    option_type_map[call_symbol.upper()] = ('认购', 'call')
                try:
                    call_tick = self.ctp.get_market_tick(call_symbol)
                    if call_tick:
                        all_found_options[call_symbol] = call_tick
                except Exception:
                    pass
            else:
                call_symbol = self._build_option_symbol(exchange_code, contract_code, 'C', strike)
                put_symbol = self._build_option_symbol(exchange_code, contract_code, 'P', strike)
                if call_symbol.upper() not in option_type_map:
                    option_type_map[call_symbol.upper()] = ('认购', 'call')
                if put_symbol.upper() not in option_type_map:
                    option_type_map[put_symbol.upper()] = ('认沽', 'put')
                try:
                    call_tick = self.ctp.get_market_tick(call_symbol)
                    put_tick = self.ctp.get_market_tick(put_symbol)
                    if call_tick:
                        all_found_options[call_symbol] = call_tick
                    if put_tick:
                        all_found_options[put_symbol] = put_tick
                except Exception:
                    pass

        options_data = []
        for symbol, tick in all_found_options.items():
            change_pct = 0.0
            pre_settlement_price = getattr(tick, 'PreSettlementPrice', 0.0)
            if pre_settlement_price > 0:
                change_pct = (tick.LastPrice / pre_settlement_price - 1) * 100

            update_time = tick.UpdateTime or ''
            if update_time:
                try:
                    if len(update_time) >= 8:
                        update_time = update_time[:8]
                    else:
                        update_time = datetime.now().strftime('%H:%M:%S')
                except Exception:
                    update_time = datetime.now().strftime('%H:%M:%S')
            else:
                update_time = datetime.now().strftime('%H:%M:%S')

            symbol_upper = symbol.upper()
            if symbol_upper in option_type_map:
                option_type_name, option_type_class = option_type_map[symbol_upper]
            else:
                option_type_name, option_type_class = self._parse_option_type(symbol)
                logging.warning(f"[期权查询] 期权类型未在构建时记录，使用解析方法: {symbol}")

            options_data.append({
                "option_name": symbol_upper,
                "product_name": chinese_name,
                "option_type": option_type_name,
                "option_type_class": option_type_class,
                "price": round(tick.LastPrice, 2),
                "change_pct": round(change_pct, 2),
                "volume": int(tick.Volume or 0),
                "position": int(tick.OpenInterest or 0),
                "amount": round(getattr(tick, 'Turnover', 0.0) or 0, 2),
                "update_time": update_time
            })

        def extract_strike(option_name):
            match = re.search(r'[CP](\d+)', option_name.upper())
            return int(match.group(1)) if match else 0

        options_data.sort(key=lambda x: extract_strike(x['option_name']))

        logging.info(f"[期权查询] 最终返回 {len(options_data)} 个期权合约")
        return options_data

    def _unsubscribe_all_options(self):
        """取消订阅所有当前订阅的期权合约"""
        if not self._subscribed_options:
            return

        if not self.ctp.quote_logined:
            logging.warning("[期权订阅] 行情服务器未登录，无法取消订阅期权合约")
            return

        options_to_unsubscribe = list(self._subscribed_options)
        self._subscribed_options.clear()

        unsubscribed_count = 0
        for option_symbol in options_to_unsubscribe:
            try:
                if self.ctp.unsubscribe_option_market_data(option_symbol):
                    unsubscribed_count += 1
                time.sleep(0.01)
            except Exception as e:
                logging.warning(f"[期权订阅] 取消订阅期权合约失败 {option_symbol}: {e}")

        logging.info(f"[期权订阅] 已取消订阅 {unsubscribed_count} 个期权合约")

    def subscribe_option_contract(self, instrument_id: str):
        """订阅期权合约行情（严格区分期权和期货）"""
        return self.ctp.subscribe_option_market_data(instrument_id)

    def get_option_tick(self, instrument_id: str):
        """获取期权合约行情数据"""
        return self.ctp.get_market_tick(instrument_id)
