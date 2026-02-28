import pandas as pd
from backtesting import Backtest, Strategy
from backtesting.lib import crossover
import numpy as np
import os

# ==================== 回测配置参数 ====================
# 时间周期选择：'1m', '5m', '10m', '15m', '30m', '60m', '1d', 'tick'
TIME_FRAME = '10m'

# 合约名称（不包含.csv扩展名，例如：'CFFEX.IC2603'）
SYMBOL = 'CFFEX.IC2603'

# 历史数据根目录
DATA_ROOT_DIR = 'data/bar_csv'

# 回测参数
INITIAL_CASH = 10000  # 初始资金
COMMISSION = 0.002    # 手续费率

# 策略参数
FAST_MA_WINDOW = 10   # 快速移动平均线周期
SLOW_MA_WINDOW = 20   # 慢速移动平均线周期
K_LINE_THRESHOLD = 1  # K线阈值，1表示最近一根K线
# =====================================================


def get_data_file_path(time_frame: str, symbol: str, data_root: str) -> str:
    """
    构建数据文件路径
    
    Args:
        time_frame: 时间周期
        symbol: 合约名称
        data_root: 数据根目录
        
    Returns:
        完整的数据文件路径
    """
    file_name = f"{symbol}.csv"
    file_path = os.path.join(data_root, time_frame, file_name)
    return file_path


def load_historical_data(time_frame: str, symbol: str, data_root: str) -> pd.DataFrame:
    """
    加载历史数据
    
    Args:
        time_frame: 时间周期
        symbol: 合约名称
        data_root: 数据根目录
        
    Returns:
        处理后的DataFrame，符合backtesting库要求
    """
    file_path = get_data_file_path(time_frame, symbol, data_root)
    
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"数据文件不存在: {file_path}")
    
    # 读取CSV文件，使用bob（bar开始时间）作为索引
    data = pd.read_csv(file_path, parse_dates=['bob'], index_col='bob')
    
    # 重命名列以符合backtesting库的要求（CSV中是小写，需要转换为首字母大写）
    data.rename(columns={
        'open': 'Open',
        'high': 'High',
        'low': 'Low',
        'close': 'Close',
        'volume': 'Volume'
    }, inplace=True)
    
    # 确保数据类型为浮点数
    data['Open'] = data['Open'].astype(float)
    data['High'] = data['High'].astype(float)
    data['Low'] = data['Low'].astype(float)
    data['Close'] = data['Close'].astype(float)
    data['Volume'] = data['Volume'].astype(float)
    
    # 确保数据按时间排序
    data.sort_index(inplace=True)
    
    return data


# 读取历史数据
print(f"正在加载数据: 时间周期={TIME_FRAME}, 合约={SYMBOL}")
data = load_historical_data(TIME_FRAME, SYMBOL, DATA_ROOT_DIR)
print(f"数据加载完成，共 {len(data)} 条记录")
print(f"数据时间范围: {data.index[0]} 至 {data.index[-1]}")

class SMACrossStrategy(Strategy):
    # 策略参数（从配置中获取）
    fast_ma_window = FAST_MA_WINDOW
    slow_ma_window = SLOW_MA_WINDOW
    k_line_threshold = K_LINE_THRESHOLD

    def init(self):
        # 初始化阶段：计算指标
        # 使用 numpy 计算移动平均线，替代 talib.SMA
        def sma(values, period):
            """计算简单移动平均线"""
            return pd.Series(values).rolling(window=period).mean().values
        
        close = self.data['Close']
        self.fast_ma = self.I(sma, close, self.fast_ma_window)
        self.slow_ma = self.I(sma, close, self.slow_ma_window)

    def next(self):
        # 获取当前价格和最近K线的最低价
        current_price = self.data['Close'][-1]
        recent_low = self.data['Low'][-self.k_line_threshold] if self.k_line_threshold > 0 else float('inf')

        print(f"当前价格: {current_price}, 最近K线最低价: {recent_low}")

        # 交易阶段：逻辑判断和执行交易
        if crossover(self.fast_ma, self.slow_ma) and not self.position:
            self.buy()  # 做多
            print("做多交易")
        elif crossover(self.slow_ma, self.fast_ma) and self.position.is_long:
            self.position.close()  # 平多仓
            print("平多仓交易")
        elif current_price < recent_low and not self.position:
            self.sell()  # 做空
            print("做空交易")
        elif crossover(self.fast_ma, self.slow_ma) and self.position.is_short:
            self.position.close()  # 平空仓
            print("平空仓交易")

# 定义一个函数来翻译统计数据
def translate_stats(stats):
    """
    安全地翻译统计数据，使用.get()方法避免KeyError
    
    Args:
        stats: backtesting库返回的统计结果
        
    Returns:
        翻译后的统计字典
    """
    # 使用.get()方法安全访问，如果键不存在则返回None
    translated = {
        '开始时间': stats.get('Start', 'N/A'),
        '结束时间': stats.get('End', 'N/A'),
        '持续时间': stats.get('Duration', 'N/A'),
        '暴露时间 [%]': stats.get('Exposure Time [%]', 'N/A'),
        '最终权益 [$]': stats.get('Equity Final [$]', 'N/A'),
        '权益峰值 [$]': stats.get('Equity Peak [$]', 'N/A'),
        '佣金 [$]': stats.get('Commissions [$]', 'N/A'),
        '收益率 [%]': stats.get('Return [%]', 'N/A'),
        '买入持有收益 [%]': stats.get('Buy & Hold Return [%]', 'N/A'),
        '年化收益 [%]': stats.get('Return (Ann.) [%]', 'N/A'),
        '年化波动率 [%]': stats.get('Volatility (Ann.) [%]', 'N/A'),
        '年化复合增长率 [%]': stats.get('CAGR [%]', 'N/A'),
        '夏普比率': stats.get('Sharpe Ratio', 'N/A'),
        '索提诺比率': stats.get('Sortino Ratio', 'N/A'),
        '卡尔玛比率': stats.get('Calmar Ratio', 'N/A'),
        '阿尔法 [%]': stats.get('Alpha [%]', 'N/A'),
        '贝塔': stats.get('Beta', 'N/A'),
        '最大回撤 [%]': stats.get('Max. Drawdown [%]', 'N/A'),
        '平均回撤 [%]': stats.get('Avg. Drawdown [%]', 'N/A'),
        '最大回撤持续时间': stats.get('Max. Drawdown Duration', 'N/A'),
        '平均回撤持续时间': stats.get('Avg. Drawdown Duration', 'N/A'),
        '交易次数': stats.get('# Trades', 'N/A'),
        '胜率 [%]': stats.get('Win Rate [%]', 'N/A'),
        '最佳交易 [%]': stats.get('Best Trade [%]', 'N/A'),
        '最差交易 [%]': stats.get('Worst Trade [%]', 'N/A'),
        '平均交易 [%]': stats.get('Avg. Trade [%]', 'N/A'),
        '最大交易持续时间': stats.get('Max. Trade Duration', 'N/A'),
        '平均交易持续时间': stats.get('Avg. Trade Duration', 'N/A'),
        '利润因子': stats.get('Profit Factor', 'N/A'),
        '期望 [%]': stats.get('Expectancy [%]', 'N/A'),
        'SQN': stats.get('SQN', 'N/A'),
        '凯利标准': stats.get('Kelly Criterion', 'N/A'),
        '策略': stats.get('_strategy', 'N/A'),
        '权益曲线': stats.get('_equity_curve', 'N/A'),
        '交易记录': stats.get('_trades', 'N/A'),
    }
    return translated

# 运行回测
print("\n" + "="*60)
print("开始回测")
print(f"初始资金: {INITIAL_CASH}")
print(f"手续费率: {COMMISSION}")
print(f"策略参数: 快速MA={FAST_MA_WINDOW}, 慢速MA={SLOW_MA_WINDOW}")
print("="*60 + "\n")

bt = Backtest(data, SMACrossStrategy, cash=INITIAL_CASH, commission=COMMISSION)
stats = bt.run()

# 翻译并输出结果
print("\n" + "="*60)
print("回测结果")
print("="*60)
translated_stats = translate_stats(stats)
for key, value in translated_stats.items():
    # 跳过内部对象和无效值，只显示可打印的统计信息
    if (not key.startswith('_') and 
        not isinstance(value, (pd.DataFrame, pd.Series)) and 
        value != 'N/A'):
        print(f"{key}: {value}")

# 可视化回测结果
bt.plot()