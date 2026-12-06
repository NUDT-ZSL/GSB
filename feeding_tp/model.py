"""小型 Transformer 摄食行为识别器：注意力投影 + FFN，群体/个体双标签头。"""

import torch
import torch.nn as nn
import torch.nn.functional as F


class Block(nn.Module):
    def __init__(self, d_model, n_heads, ffn_dim):
        super().__init__()
        self.n_heads = n_heads
        self.ln1 = nn.LayerNorm(d_model)
        self.qkv = nn.Linear(d_model, 3 * d_model, bias=False)
        self.o = nn.Linear(d_model, d_model, bias=False)
        self.ln2 = nn.LayerNorm(d_model)
        self.w1 = nn.Linear(d_model, ffn_dim, bias=False)
        self.w2 = nn.Linear(ffn_dim, d_model, bias=False)

    def forward(self, x):
        bsz, seq, dim = x.shape
        head_dim = dim // self.n_heads
        h = self.ln1(x)
        qkv = self.qkv(h).view(bsz, seq, 3, self.n_heads, head_dim).permute(2, 0, 3, 1, 4)
        q, k, v = qkv[0], qkv[1], qkv[2]
        attn = F.scaled_dot_product_attention(q, k, v)
        attn = attn.permute(0, 2, 1, 3).reshape(bsz, seq, dim)
        x = x + self.o(attn)
        x = x + self.w2(F.gelu(self.w1(self.ln2(x))))
        return x


class BehaviorModel(nn.Module):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = dict(cfg)
        self.tok_emb = nn.Embedding(cfg["vocab_size"], cfg["d_model"])
        self.layers = nn.ModuleList(
            [Block(cfg["d_model"], cfg["n_heads"], cfg["ffn_dim"]) for _ in range(cfg["n_layers"])]
        )
        self.ln_f = nn.LayerNorm(cfg["d_model"])
        self.group_head = nn.Linear(cfg["d_model"], cfg["n_group_labels"], bias=False)
        self.individual_head = nn.Linear(cfg["d_model"], cfg["n_individual_labels"], bias=False)

    def forward(self, ids):
        x = self.tok_emb(ids)
        for layer in self.layers:
            x = layer(x)
        x = self.ln_f(x).mean(dim=1)
        return self.group_head(x), self.individual_head(x)


def sharded_tensor_spec(cfg):
    """张量并行切分规则：QKV/W1 按列(轴0)切，O/W2 按行(轴1)切。"""
    spec = []
    for i in range(cfg["n_layers"]):
        spec.append((f"layers.{i}.qkv.weight", 0, "column"))
        spec.append((f"layers.{i}.o.weight", 1, "row"))
        spec.append((f"layers.{i}.w1.weight", 0, "column"))
        spec.append((f"layers.{i}.w2.weight", 1, "row"))
    return spec


def replicated_tensor_names(model, cfg):
    sharded = {name for name, _, _ in sharded_tensor_spec(cfg)}
    return [name for name, _ in model.named_parameters() if name not in sharded]


def init_model_state(cfg, seed):
    """固定种子初始化基座参数，返回 state_dict（CPU, float32）。"""
    torch.manual_seed(seed)
    model = BehaviorModel(cfg)
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
