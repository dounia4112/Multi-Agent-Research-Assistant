## Executive Summary  
The Transformer architecture, introduced in *Attention Is All You Need*, replaces recurrent and convolutional layers with self‑attention, enabling fully parallel processing of sequences. Its encoder‑decoder stack, multi‑head attention, feed‑forward networks, residual connections, and positional encodings together allow the model to capture long‑range dependencies efficiently and achieve state‑of‑the‑art performance on sequence‑to‑sequence tasks.

## Key Findings  
- **Encoder‑decoder design**: Two separate stacks—encoders for contextualizing input tokens, decoders for generating output tokens with causal masking and cross‑attention to encoder outputs.  
- **Self‑attention mechanism**: Computes weighted sums of all tokens via Query, Key, and Value vectors, allowing every token to attend to every other token in the same layer.  
- **Parallelism**: Unlike RNNs, Transformers process entire sequences simultaneously, drastically speeding up training and inference.  
- **Layer composition**: Each encoder layer has two sub‑layers (self‑attention + feed‑forward), each decoder layer has three (masked self‑attention + cross‑attention + feed‑forward).  
- **Residual + Layer Normalization**: Applied after each sub‑layer to stabilize training and preserve gradient flow.  
- **Positional encoding**: Adds absolute position information to token embeddings, essential for sequence order awareness.  
- **Feed‑forward networks**: Two‑layer, position‑wise MLPs that introduce non‑linearity and most of the model’s parameters.  
- **Output generation**: Decoder’s final layer outputs logits over the vocabulary, passed through softmax to produce probability distributions for next tokens.

## Analysis  
The Transformer’s core innovation lies in its self‑attention mechanism, which replaces sequential processing with a global interaction model. By computing attention scores across all token pairs, the network captures long‑range dependencies that were difficult for RNNs to learn due to vanishing gradients and limited parallelism. The multi‑head variant further enriches this capability by allowing the model to focus on different representation subspaces simultaneously, enhancing expressiveness without a proportional increase in computational cost.

The encoder‑decoder architecture extends this idea to sequence‑to‑sequence tasks. The encoder’s contextualized representations provide a rich “memory” that the decoder can attend to through cross‑attention, while the causal mask ensures that predictions depend only on past tokens, preserving the autoregressive property necessary for generation. Residual connections and layer normalization mitigate training instability, especially in deep stacks, and the feed‑forward layers act as powerful non‑linear transformations that refine the attention outputs. Together, these design choices yield a model that is both highly parallelizable and capable of modeling complex linguistic structures, which explains its dominance in NLP and its rapid adoption in vision and multimodal domains.

## References  
- Vaswani, A., et al. *Attention Is All You Need*. 2017.  
- “Transformer Architecture Overview.” *apxml.com*, https://apxml.com/zh/courses/introduction-to-transformer-models/chapter-3-transformer-encoder-decoder-architecture/transformer-architecture-overview.  
- “Transformer (deep learning) – Architecture.” *Wikipedia*, https://en.wikipedia.org/wiki/Transformer_(deep_learning).  
- “What is a Transformer Model?” *Medium*, https://medium.com/@rapidinnovation/what-is-a-transformer-model-1bc2d3466f3c.  
- “What is the Self‑Attention Mechanism?” *The Last Tech*, https://www.thelasttech.com/ai/what-is-self-attention-mechanism-in-transformer-models.  
- “EE599 Project 12: Transformer and Self‑Attention mechanism.” YouTube, https://www.youtube.com/watch?v=5T38-2J5CcY.  
- “Transformer Encoder–Decoder Architecture.” *Emergent Mind*, https://www.emergentmind.com/topics/transformer-encoder-decoder-architecture.
