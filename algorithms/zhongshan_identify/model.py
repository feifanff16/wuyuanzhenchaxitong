"""
RBi-RNN: Reconstructed Bidirectional Recurrent Neural Network
for radar emitter identification.

Based on the model described in:
"基于重构双向循环神经网络的辐射源识别方法" (内容.docx)

Architecture overview:
  PDW (DTOA, RF, PW)
    → Quantization + One-hot (preprocessing, outside model)
    → Embedding (per parameter) → Concat
    → Encoder: [(m-1)×GRU → Bi-GRU → FC] → Classifier
    → Decoder: [Bi-GRU → (m-1)×GRU (skip-connect) → Bi-GRU → 2×FC] → Reconstruction
    → Combined Loss: CrossEntropy + λ1×MSE + λ2×CenterLoss
"""

import torch
import torch.nn as nn
import torch.nn.functional as F


class CenterLoss(nn.Module):
    """Center loss for intra-class feature compactness.

    L_center = 0.5 * sum(||x_i - c_{y_i}||^2)

    where c_{y_i} is the center of class y_i, updated during training.
    Used to make latent representations of the same class more compact.

    Reference: Wen et al., ECCV 2016
    """

    def __init__(self, num_classes: int, feat_dim: int):
        super().__init__()
        self.num_classes = num_classes
        self.feat_dim = feat_dim
        self.centers = nn.Parameter(torch.randn(num_classes, feat_dim), requires_grad=False)

    def forward(self, x: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        """
        Args:
            x: feature tensor (batch, seq_len, feat_dim) or (batch, feat_dim)
            labels: class labels (batch, seq_len) or (batch,)
        Returns:
            scalar center loss
        """
        if x.dim() == 3:
            batch_size, seq_len, feat_dim = x.shape
            x = x.reshape(-1, feat_dim)
            labels = labels.reshape(-1)

        # (N, feat_dim)  centres for each sample
        centers_batch = self.centers[labels.long()]
        loss = (x - centers_batch).pow(2).sum(dim=-1).mean() * 0.5
        return loss


class RBiRNN(nn.Module):
    """Reconstructed Bidirectional RNN for radar emitter identification.

    The model consists of:
      - Parameter embedding layers (DTOA, RF, PW)
      - Encoder: (m-1) unidirectional GRU + 1 single-layer Bi-GRU + 1 FC
      - Decoder: Bi-GRU + (m-1) GRU (w/ skip connections from encoder) + Bi-GRU + 2×FC
      - Classifier (applied to encoder output)

    Args:
        dtoa_vocab_size: vocabulary size of quantized DTOA
        rf_vocab_size:   vocabulary size of quantized RF
        pw_vocab_size:   vocabulary size of quantized PW
        embedding_dim:   dimension of each parameter embedding vector
        hidden_size:     hidden dimension of every GRU cell
        m:               depth parameter (encoder = (m-1) GRU + 1 Bi-GRU); m >= 2
        num_classes:     number of radar emitter classes
        dropout:         dropout rate applied after GRU layers (0 = no dropout)
    """

    def __init__(
        self,
        dtoa_vocab_size: int,
        rf_vocab_size: int,
        pw_vocab_size: int,
        embedding_dim: int = 32,
        hidden_size: int = 128,
        m: int = 3,
        num_classes: int = 6,
        dropout: float = 0.0,
    ):
        super().__init__()
        assert m >= 2, f"m must be >= 2, got {m}"

        self.embedding_dim = embedding_dim
        self.hidden_size = hidden_size
        self.m = m
        self.input_size = embedding_dim * 3  # concat of 3 parameter embeddings
        self.num_classes = num_classes

        dropout_cls = nn.Dropout(dropout) if dropout > 0 else nn.Identity()

        # ---- PDW Parameter Embedding ----
        # Each quantized parameter index → dense embedding vector
        self.embed_dtoa = nn.Embedding(dtoa_vocab_size, embedding_dim, padding_idx=0)
        self.embed_rf   = nn.Embedding(rf_vocab_size,   embedding_dim, padding_idx=0)
        self.embed_pw   = nn.Embedding(pw_vocab_size,   embedding_dim, padding_idx=0)

        # ---- Encoder ----
        # (m-1) unidirectional GRU modules
        self.enc_grus = nn.ModuleList()
        enc_in = self.input_size
        for _ in range(m - 1):
            self.enc_grus.append(nn.GRU(enc_in, hidden_size, batch_first=True))
            enc_in = hidden_size

        # 1 single-layer Bi-GRU  (output = hidden_size per direction)
        self.enc_bigru = nn.GRU(hidden_size, hidden_size, batch_first=True, bidirectional=True)

        # 1 FC layer: Bi-GRU output (hidden_size*2) → X_out (hidden_size)
        self.enc_fc = nn.Linear(hidden_size * 2, hidden_size)

        # Dropout
        self.dropout = dropout_cls

        # Classifier (produces logits; softmax applied externally or in loss)
        self.classifier = nn.Linear(hidden_size, num_classes)

        # ---- Decoder ----
        # FC to transform Bi-GRU state for decoder initialisation
        self.dec_state_fc = nn.Linear(hidden_size * 2, hidden_size)

        # (m-1) GRU modules: input = hidden_size*2, output = hidden_size
        #   First GRU: input = Bi-GRU_Em output
        #   Later GRUs: input = concat(prev_dec_out, enc_skip)
        self.dec_grus = nn.ModuleList()
        for _ in range(m - 1):
            self.dec_grus.append(nn.GRU(hidden_size * 2, hidden_size, batch_first=True))

        # 1 Bi-GRU in decoder: input = hidden_size*2, output = hidden_size*2
        self.dec_bigru = nn.GRU(hidden_size * 2, hidden_size, batch_first=True, bidirectional=True)

        # 2 FC layers for reconstruction
        self.dec_fc1 = nn.Linear(hidden_size * 2, hidden_size)
        self.dec_fc2 = nn.Linear(hidden_size, self.input_size)

    def forward(self, dtoa, rf, pw):
        """Forward pass of the full RBi-RNN model.

        Args:
            dtoa: quantised DTOA indices  (batch, seq_len)
            rf:   quantised RF indices    (batch, seq_len)
            pw:   quantised PW indices    (batch, seq_len)

        Returns:
            logits:        classification logits  (batch, seq_len, num_classes)
            reconstruction: reconstructed input   (batch, seq_len, input_size)
            x_original:    original (embedded) input (batch, seq_len, input_size)
                            used for reconstruction loss calculation
            features:      encoder features X_out (batch, seq_len, hidden_size)
                            used for center loss calculation
        """
        # ---- PDW Embedding & Concatenation ----
        dtoa_emb = self.embed_dtoa(dtoa)        # (B, S, embed_dim)
        rf_emb   = self.embed_rf(rf)            # (B, S, embed_dim)
        pw_emb   = self.embed_pw(pw)            # (B, S, embed_dim)
        x = torch.cat([dtoa_emb, rf_emb, pw_emb], dim=-1)  # (B, S, input_size)

        # ---- Encoder ----
        enc_outputs = []   # store intermediate outputs for decoder skip connections

        h = x
        for gru in self.enc_grus:
            h, _ = gru(h)
            h = self.dropout(h)
            enc_outputs.append(h)               # (B, S, hidden_size)

        # Bi-GRU
        h, bi_state = self.enc_bigru(h)         # (B, S, hidden_size*2)
        enc_outputs.append(h)                   # last entry = Bi-GRU output

        # FC → X_out (features for classification & center loss)
        x_out = self.enc_fc(h)                  # (B, S, hidden_size)
        x_out = self.dropout(x_out)

        # Classifier → logits
        logits = self.classifier(x_out)         # (B, S, num_classes)

        # ---- Decoder (Input Reconstruction) ----
        # Initial hidden state: combine forward/backward states
        # bi_state: (2, B, hidden_size) for single-layer Bi-GRU
        dec_hidden = torch.cat([bi_state[0:1], bi_state[1:2]], dim=-1)  # (1, B, hidden_size*2)
        dec_hidden = self.dec_state_fc(dec_hidden)                     # (1, B, hidden_size)

        # Decoder input sequence = Bi-GRU_Em output
        d = h                                           # (B, S, hidden_size*2)

        # (m-1) GRU modules with skip connections from encoder
        for i in range(self.m - 1):
            d, _ = self.dec_grus[i](d)                  # (B, S, hidden_size)
            d = self.dropout(d)
            # Concat with corresponding encoder module output
            #   → feeds as input to next decoder module
            d = torch.cat([d, enc_outputs[i]], dim=-1)  # (B, S, hidden_size*2)

        # Decoder Bi-GRU
        d, _ = self.dec_bigru(d)                        # (B, S, hidden_size*2)
        d = self.dropout(d)

        # 2 FC layers for reconstruction
        d = F.relu(self.dec_fc1(d))                     # (B, S, hidden_size)
        reconstruction = self.dec_fc2(d)                # (B, S, input_size)

        return logits, reconstruction, x, x_out

    def predict(self, dtoa, rf, pw):
        """Inference helper: returns class predictions and probabilities.

        Args:
            dtoa, rf, pw: quantised PDW parameter indices, each (batch, seq_len)

        Returns:
            predictions:   class index per pulse  (batch, seq_len)
            probabilities: softmax probabilities  (batch, seq_len, num_classes)
        """
        logits, _, _, _ = self.forward(dtoa, rf, pw)
        probs = F.softmax(logits, dim=-1)
        preds = probs.argmax(dim=-1)
        return preds, probs


class RBiRNNLoss(nn.Module):
    """Combined loss for RBi-RNN training.

    L = L_ce + λ₁ · L_recon + λ₂ · L_center

    where:
      L_ce     — cross-entropy loss (classification accuracy)
      L_recon  — MSE reconstruction loss (input vs decoder output)
      L_center — center loss (intra-class compactness of X_out)

    Args:
        num_classes:   number of emitter classes
        feat_dim:      feature dimension (hidden_size of encoder FC output)
        lambda_recon:  weight for reconstruction loss
        lambda_center: weight for center loss
    """

    def __init__(
        self,
        num_classes: int,
        feat_dim: int,
        lambda_recon: float = 1.0,
        lambda_center: float = 0.5,
    ):
        super().__init__()
        self.lambda_recon = lambda_recon
        self.lambda_center = lambda_center
        self.ce_loss = nn.CrossEntropyLoss()
        self.recon_loss = nn.MSELoss()
        self.center_loss_fn = CenterLoss(num_classes, feat_dim)

    def forward(self, logits, reconstruction, x_original, features, labels):
        """Compute combined loss.

        Args:
            logits:        (batch, seq_len, num_classes)  — classifier output
            reconstruction: (batch, seq_len, input_size)   — decoder output
            x_original:    (batch, seq_len, input_size)    — original embedded input
            features:      (batch, seq_len, feat_dim)      — X_out for center loss
            labels:        (batch, seq_len)                — ground-truth class labels

        Returns:
            total_loss: scalar tensor
            loss_dict:  dict of individual loss components for logging
        """
        batch_size, seq_len, num_classes = logits.shape

        # 1. Cross-entropy loss
        logits_flat = logits.reshape(-1, num_classes)
        labels_flat = labels.reshape(-1)
        loss_ce = self.ce_loss(logits_flat, labels_flat)

        # 2. Reconstruction loss (MSE)
        loss_recon = self.recon_loss(reconstruction, x_original)

        # 3. Center loss
        loss_center = self.center_loss_fn(features, labels)

        # Total
        total_loss = loss_ce + self.lambda_recon * loss_recon + self.lambda_center * loss_center

        return total_loss, {
            "loss_ce": loss_ce.item(),
            "loss_recon": loss_recon.item(),
            "loss_center": loss_center.item(),
        }
