#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
登录行情和交易服务器，获取账户信息
"""

import warnings
import json
import time
import threading
import os
import sys

# 添加项目根目录到 sys.path（example 在项目根下，需向上一级）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Ctp_Wra.quote import CtpQuote
from Ctp_Wra.trade import CtpTrade


class AccountInfoManager:
    """账户信息管理器"""
    
    def __init__(self, config_path=None):
        """初始化
        
        :param config_path: 配置文件路径
        """
        # 默认使用 Config/config.json（优先项目根目录，因 example 在项目根下）
        if config_path is None:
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

        self.investor_id = str(account_cfg.get('investor_id', '')).strip()
        self.password = str(account_cfg.get('password', '')).strip()
        self.broker = str(server_cfg.get('broker', '')).strip()
        self.front_trade = _normalize_front(server_cfg.get('trade_front', ''))
        self.front_quote = _normalize_front(server_cfg.get('market_front', ''))
        self.appid = str(server_cfg.get('appid', '')).strip()
        self.auth_code = str(server_cfg.get('auth_code', '')).strip()
        
        # 创建行情和交易对象
        self.quote = CtpQuote()
        self.trade = CtpTrade()
        
        # 登录状态
        self.quote_logined = False
        self.trade_logined = False
        
        # 账户信息
        self.account_info = None
        
        # 账户信息查询完成标志
        self.account_query_done = False
        
        # 设置回调函数
        self._setup_callbacks()
        
        # 重写交易账户查询回调
        self._override_trade_callbacks()
        
    def _setup_callbacks(self):
        """设置回调函数"""
        # 行情回调
        self.quote.OnConnected = self._on_quote_connected
        self.quote.OnUserLogin = self._on_quote_login
        
        # 交易回调
        self.trade.OnConnected = self._on_trade_connected
        self.trade.OnUserLogin = self._on_trade_login
        # 禁用合约状态信息打印
        self.trade.OnInstrumentStatus = self._on_instrument_status
        
    def _override_trade_callbacks(self):
        """重写交易账户查询回调"""
        # 保存原始回调
        original_on_account = self.trade._OnRspQryAccount
        
        def on_account_wrapper(pTradingAccount, pRspInfo, nRequestID, bIsLast):
            """包装账户查询回调"""
            # 调用原始回调
            original_on_account(pTradingAccount, pRspInfo, nRequestID, bIsLast)
            # 如果是最后一条，设置标志
            if bIsLast:
                self.account_query_done = True
        
        # 替换回调
        self.trade._OnRspQryAccount = on_account_wrapper
        
    def _on_quote_connected(self, obj):
        """行情连接成功回调"""
        print('[行情] 连接成功，正在登录...')
        self.quote.ReqUserLogin(self.investor_id, self.password, self.broker)
        
    def _on_quote_login(self, obj, info):
        """行情登录回调"""
        if info.ErrorID == 0:
            print(f'[行情] 登录成功')
            self.quote_logined = True
        else:
            print(f'[行情] 登录失败: {info.ErrorMsg}')
            
    def _on_trade_connected(self, obj):
        """交易连接成功回调"""
        print('[交易] 连接成功，正在登录...')
        # 交易登录需要认证
        self.trade.ReqUserLogin(
            user=self.investor_id,
            pwd=self.password,
            broker=self.broker,
            appid=self.appid,
            auth_code=self.auth_code
        )
        
    def _on_trade_login(self, obj, info):
        """交易登录回调"""
        if info.ErrorID == 0:
            print(f'[交易] 登录成功')
            self.trade_logined = True
            # 登录成功后，等待一下再查询账户信息
            time.sleep(2)
            self._query_account_info()
        else:
            print(f'[交易] 登录失败: {info.ErrorMsg}')
            
    def _on_instrument_status(self, obj, inst: str, status):
        """合约状态回调（不打印任何信息）"""
        pass
            
    def _query_account_info(self):
        """查询账户信息"""
        print('[交易] 正在查询账户信息...')
        try:
            self.trade.ReqQryAccount()
            self._display_account_info()
        except Exception as e:
            print(f'[警告] 账户信息查询失败: {e}')
        
    def _display_account_info(self):
        """显示账户信息"""
        if self.trade.account is None:
            print('[错误] 账户信息未获取到，请稍后重试')
            return
            
        account = self.trade.account
        print('\n' + '='*60)
        print('账户信息')
        print('='*60)
        print(f'账户权益（动态权益）: {account.Fund:.2f} 元')
        print(f'账户可用资金: {account.Available:.2f} 元')
        print(f'持仓盈亏: {account.PositionProfit:.2f} 元')
        print(f'平仓盈亏: {account.CloseProfit:.2f} 元')
        print(f'手续费: {account.Commission:.2f} 元')
        print(f'保证金: {account.CurrMargin:.2f} 元')
        print(f'冻结资金: {account.FrozenCash:.2f} 元')
        print(f'风险度: {account.Risk:.4f}')
        print('='*60 + '\n')
        
    def connect_and_login(self):
        """连接并登录"""
        print('开始连接服务器...')
        
        # 连接行情服务器
        print(f'[行情] 正在连接: {self.front_quote}')
        self.quote.ReqConnect(self.front_quote)
        
        # 连接交易服务器
        print(f'[交易] 正在连接: {self.front_trade}')
        self.trade.ReqConnect(self.front_trade)
        
        # 等待连接和登录完成
        print('等待登录完成...')
        max_wait = 30  # 最大等待30秒
        start_time = time.time()
        
        while time.time() - start_time < max_wait:
            if self.quote_logined and self.trade_logined:
                print('登录完成！')
                return True
            time.sleep(0.5)
            
        print('登录超时！')
        return False
        
    def get_account_info(self):
        """获取账户信息（公开方法）"""
        if not self.trade_logined:
            print('[错误] 交易服务器未登录，无法获取账户信息')
            return None
            
        # 查询账户信息
        try:
            self.trade.ReqQryAccount()
            if self.trade.account:
                return {
                    '账户权益': self.trade.account.Fund,
                    '账户可用资金': self.trade.account.Available,
                    '持仓盈亏': self.trade.account.PositionProfit,
                    '平仓盈亏': self.trade.account.CloseProfit,
                    '手续费': self.trade.account.Commission,
                    '保证金': self.trade.account.CurrMargin,
                    '冻结资金': self.trade.account.FrozenCash,
                    '风险度': self.trade.account.Risk
                }
        except Exception as e:
            print(f'[警告] 账户信息查询失败: {e}')
        return None
        
    def disconnect(self):
        """断开连接"""
        print('正在断开连接...')
        if self.quote_logined:
            self.quote.ReqUserLogout()
        if self.trade_logined:
            self.trade.ReqUserLogout()
        print('已断开连接')


def main():
    """主函数"""
    try:
        # 创建账户信息管理器
        manager = AccountInfoManager()
        
        # 连接并登录
        if manager.connect_and_login():
            # 再次查询并显示账户信息（登录回调中已经查询过一次，这里再次查询确保获取最新数据）
            time.sleep(1)
            manager._query_account_info()
            
            # 保持连接，可以持续查询
            print('\n提示：可以随时调用 manager.get_account_info() 获取最新账户信息')
            print('按 Enter 键退出...')
            input()
        else:
            print('登录失败，程序退出')
            
    except KeyboardInterrupt:
        print('\n用户中断')
    except Exception as e:
        print(f'发生错误: {e}')
        import traceback
        traceback.print_exc()
    finally:
        # 断开连接
        if 'manager' in locals():
            manager.disconnect()


if __name__ == '__main__':
    main()
