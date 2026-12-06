"""因果语言建模样本构造（业务要求 1）与批次划分落盘（业务要求 8）。

规则：
- 字符级词表，样本编码为 [BOS] + 字符序列 + [EOS]；
- 按真实长度分块，块内绝不混入其他样本的词元，因此任何位置的
  标签都不会跨越样本边界取到另一个样本的开头词元；
- 每块末位之后的预测位置（块尾与填充位）标签一律为 IGNORE_INDEX；
- 超长样本分块后保留源样本标识 sample_id 与 chunk_index。
"""

from .common import (BOS_TOKEN, EOS_TOKEN, IGNORE_INDEX, PAD_TOKEN,
                     make_rng, read_json, write_json)


def build_vocab(corpus):
    freq = {}
    for row in corpus:
        for ch in row["text"]:
            freq[ch] = freq.get(ch, 0) + 1
    chars = sorted(freq, key=lambda c: (-freq[c], c))
    vocab = {PAD_TOKEN: 0, BOS_TOKEN: 1, EOS_TOKEN: 2}
    for ch in chars:
        vocab[ch] = len(vocab)
    return vocab


def encode_sample(text, vocab):
    ids = [vocab[BOS_TOKEN]]
    ids.extend(vocab[ch] for ch in text)
    ids.append(vocab[EOS_TOKEN])
    return ids


def build_blocks(corpus, vocab, block_size):
    """把每个样本切成不超过 block_size 的块，并生成标签与掩码。"""
    blocks = []
    for row in corpus:
        ids = encode_sample(row["text"], vocab)
        chunks = [ids[i:i + block_size] for i in range(0, len(ids), block_size)]
        for chunk_index, chunk in enumerate(chunks):
            length = len(chunk)
            input_ids = chunk + [vocab[PAD_TOKEN]] * (block_size - length)
            labels = [IGNORE_INDEX] * block_size
            # 位置 i 预测词元 i+1；块内最后一个真实词元之后的位置全部忽略，
            # 既屏蔽了填充位，也保证标签不越出本块（更不会跨样本）。
            for i in range(length - 1):
                labels[i] = chunk[i + 1]
            blocks.append({
                "block_id": len(blocks),
                "sample_id": row["id"],
                "sample_type": row["type"],
                "chunk_index": chunk_index,
                "num_chunks": len(chunks),
                "true_length": length,
                "input_ids": input_ids,
                "labels": labels,
                "n_valid_labels": length - 1,
            })
    return blocks


def make_batch_order(n_blocks, micro_batch_size, accum_steps, num_epochs, seed):
    """生成逐 epoch 的样本顺序并切成微批次；参考运行复用同一文件。

    更新次数恒为 ceil(微批次数 / accum_steps)，尾批次不足一个完整
    累积窗口时由训练引擎补零贡献的空批次（业务要求 4）。
    """
    epochs = []
    for epoch in range(num_epochs):
        rng = make_rng(seed, epoch)
        order = rng.permutation(n_blocks).tolist()
        micro_batches = [
            order[i:i + micro_batch_size]
            for i in range(0, len(order), micro_batch_size)
        ]
        epochs.append({"epoch": epoch, "order": order,
                       "micro_batches": micro_batches})
    n_micro = sum(len(e["micro_batches"]) for e in epochs)
    ceil_div = -(-n_micro // accum_steps)
    return {
        "seed": seed,
        "micro_batch_size": micro_batch_size,
        "accum_steps": accum_steps,
        "num_epochs": num_epochs,
        "n_blocks": n_blocks,
        "n_micro_batches": n_micro,
        "n_updates": ceil_div,
        "epochs": epochs,
    }


def save_blocks(path, blocks):
    write_json(path, {"blocks": blocks})


def load_blocks(path):
    return read_json(path)["blocks"]
