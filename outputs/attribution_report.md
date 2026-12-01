# 梯度偏差归因报告（离线生成，固定种子可复现）

- 种子: `20261202`
- 工具版本: `acoustic_audit 1.0.0` / NumPy 2.5.5 / Python 3.14.4

## 总体判定

- 主固定种子图梯度账本与中心差分全部在声明容差内，保守融合结构等价；对数定义域边界人工样本正确判定激进融合改变可微语义（低频 [20.0, 180.0] Hz，受影响节点 ['n_cal_bias', 'n_db_scale', 'n_floor', 'n_log', 'n_loss', 'n_power', 'n_re']）；有限精度样本正确归类。
- 决策建议: 可以推进本次调参：工具自身的逐元素融合不改变可微语义，主图低频段预测误差没有梯度账本/融合核对证据支持‘融合致因’；应依据 gradient_ledger.json 中 p_alpha（材料吸声系数）与 p_mic_pos 的梯度/敏感性开展材料参数拟合校准。若设计师实际采用的是边界样本中log(power(x))->2log(x) 式激进合并，则必须回退该融合——它在低频零穿越 bin 破坏对数定义域。

## 场景: main_seed_room_graph

- 图描述: 固定种子房间脉冲响应对数功率谱预测计算图（主样例）
- 发现数: 2；分类计数: {'finite_precision_accumulation': 0, 'log_domain_boundary': 2, 'operator_fusion_order': 0, 'unclassified': 0}
- 材料吸声系数梯度 L2 按频段: 2.135e-01, 2.135e-01, 2.135e-01, 2.135e-01, 2.135e-01, 2.135e-01

### ATTR-DOMAIN-n_power [primary=log_domain_boundary]
- 节点: `n_power` (power_spectrum)；严重度: boundary_warning
- 相关频段: band_3 [355, 710]; band_4 [710, 1420]; band_5 [1420, 2800]
- 实测: {"min": 6.2003400084820716e-15, "nonpositive_count": 0, "nonpositive_indices": [], "near_zero_positive_count": 26, "max_inverse_derivative": 161281477891857.38}
  - 候选类 `log_domain_boundary` (medium): 对数输入贴近 0，局部导数 1/x 急剧放大，属定义域边界敏感区
- 判定依据: 直接中间量证据：对数参数张量 min=6.2003400084820716e-15，非正下标=[]，按频段定位到 high_1kHz, high_2kHz, mid_500Hz 对应坐标

### ATTR-DOMAIN-n_logspec [primary=log_domain_boundary]
- 节点: `n_logspec` (element_log)；严重度: boundary_warning
- 相关频段: band_3 [355, 710]; band_4 [710, 1420]; band_5 [1420, 2800]
- 实测: {"min": 1.0000558030600764e-10, "nonpositive_count": 0, "nonpositive_indices": [], "near_zero_positive_count": 26, "max_inverse_derivative": 9999442000.537313}
  - 候选类 `log_domain_boundary` (medium): 对数输入贴近 0，局部导数 1/x 急剧放大，属定义域边界敏感区
- 判定依据: 直接中间量证据：对数参数张量 min=1.0000558030600764e-10，非正下标=[]，按频段定位到 high_1kHz, high_2kHz, mid_500Hz 对应坐标

## 场景: manual_log_boundary

- 图描述: 对数定义域边界人工样本（原始合法链：先功率后对数+地板）
- 发现数: 4；分类计数: {'finite_precision_accumulation': 0, 'log_domain_boundary': 3, 'operator_fusion_order': 1, 'unclassified': 0}

### ATTR-DOMAIN-n_power [primary=log_domain_boundary]
- 节点: `n_power` (power_spectrum)；严重度: boundary_warning
- 相关频段: band_0 [20.0, 180.0]
- 实测: {"min": 0.0, "nonpositive_count": 2, "nonpositive_indices": [[0, 0]], "near_zero_positive_count": 2, "max_inverse_derivative": 1.5999999999999997e+17}
  - 候选类 `log_domain_boundary` (medium): 对数输入贴近 0，局部导数 1/x 急剧放大，属定义域边界敏感区
- 判定依据: 直接中间量证据：对数参数张量 min=0.0，非正下标=[[0, 0]]，按频段定位到 low_63_125Hz 对应坐标

### ATTR-DOMAIN-n_log [primary=log_domain_boundary]
- 节点: `n_log` (element_log)；严重度: boundary_warning
- 相关频段: band_0 [20.0, 180.0]
- 实测: {"min": 1e-12, "nonpositive_count": 0, "nonpositive_indices": [], "near_zero_positive_count": 4, "max_inverse_derivative": 1000000000000.0}
  - 候选类 `log_domain_boundary` (medium): 对数输入贴近 0，局部导数 1/x 急剧放大，属定义域边界敏感区
- 判定依据: 直接中间量证据：对数参数张量 min=1e-12，非正下标=[]，按频段定位到 low_63_125Hz 对应坐标

### ATTR-DOMAIN-n_naive_merge [primary=log_domain_boundary]
- 节点: `n_naive_merge` (fused_naive_logpower)；严重度: critical_domain_violation
- 相关频段: band_0 [20.0, 180.0]
- 实测: {"min": -2.5e-09, "nonpositive_count": 4, "nonpositive_indices": [[0, 0], [0, 1]], "near_zero_positive_count": 0, "max_inverse_derivative": 3.3333333333333335}
  - 候选类 `log_domain_boundary` (high): 对数定义域要求输入严格为正；该中间量在低频坐标处到达 0/负值
- 判定依据: 直接中间量证据：对数参数张量 min=-2.5e-09，非正下标=[[0, 0], [0, 1]]，按频段定位到 low_63_125Hz 对应坐标

### ATTR-FUSION-designer_aggressive_merge [primary=operator_fusion_order]
- 节点: `n_naive_merge` (fusion_product)；严重度: semantic_change
- 相关频段: band_0 [20.0, 180.0]
- 频段范围(Hz): [20.0, 180.0]
- 实测: {"verdict": "semantic_change_detected", "failed_products": [{"fusion_id": "F-CANDIDATE", "fused_node_id": "n_naive_merge"}], "conclusion": "融合改变了可微语义：候选融合在链输出/边界梯度上超出容差，受影响原始节点与频段见 affected_original_nodes / affected_bands"}
  - 候选类 `operator_fusion_order` (high): 等价性核对（容差 {'rtol': 1e-09, 'atol': 1e-12}）判定 designer_aggressive_merge 改变可微语义
  - 候选类 `log_domain_boundary` (high): 融合候选内部对数的输入中间量在低频带越界/贴边，说明融合重排了幂/对数定义域顺序
- 判定依据: 同一节点存在融合顺序与对数边界两类候选时，判定依据为：原始图链在相同低频坐标上保持有限且账本与中心差分一致，而融合候选的输出/边界梯度超出容差，且候选改写规则（log(power(x)) -> 2 log(x)）丢弃了平方非负守卫与地板；越界中间量定位在频段 [20.0, 180.0] Hz。故根因归类为算子融合顺序，对数定义域边界是其触发机制。

## 场景: manual_fp_accum

- 图描述: 有限精度累积人工样本（三次项+16 级缩放链，粗步长 FD）
- 发现数: 1；分类计数: {'finite_precision_accumulation': 1, 'log_domain_boundary': 0, 'operator_fusion_order': 0, 'unclassified': 0}

### ATTR-LEDGER-n_x [primary=finite_precision_accumulation]
- 节点: `n_x` (constant)；严重度: exceed_tolerance
- 实测: {"status": "exceed_tolerance", "max_abs_err": 8.138967601656333e-05, "max_rel_err": 3.333222228777072e-05, "n_over_tolerance": 4, "n_nonfinite": 0, "declared_tolerance": {"rtol": 1e-07, "atol": 1e-12, "fd_step": 0.01}}
  - 候选类 `finite_precision_accumulation` (high): 中心差分偏差随步长缩小呈二次收敛：h=0.01 时 rel_err=3.333e-05，h=1e-06 时 rel_err=8.261e-11；解析梯度与细步长 FD 一致，偏差来自有限差分截断/浮点累积而非可微语义
- 判定依据: h 扫掠呈现有限精度收敛特征

