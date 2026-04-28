from __future__ import annotations

import torch
import torch.nn as nn
from typing import Optional, Tuple


class EDRNCell(nn.Module):
    """
    Explicit Duration Recurrent Network (EDRN) cell.

    This implementation follows the paper's state design:
    - N macrostates and M substates.
    - Cell/state tensor c_t shaped [batch, N, M].
    - Transition-informed hidden summary h_t shaped [batch, N].
    """

    def __init__(
        self,
        input_size: int,
        num_macrostates: int,
        num_substates: int,
        disable_input_gate: bool = False,
        disable_forget_gate: bool = False,
        disable_output_gate: bool = False,
        disable_tanh_gate: bool = False,
    ):
        super().__init__()
        self.input_size = input_size
        self.num_macrostates = num_macrostates
        self.num_substates = num_substates
        self.disable_input_gate = disable_input_gate
        self.disable_forget_gate = disable_forget_gate
        self.disable_output_gate = disable_output_gate
        self.disable_tanh_gate = disable_tanh_gate

        n = num_macrostates
        m = num_substates
        nm = n * m

        # Gate projections (Eq. 2-5 style).
        self.f_h = nn.Linear(n, nm)
        self.f_x = nn.Linear(input_size, nm, bias=False)

        self.i_h = nn.Linear(n, nm)
        self.i_x = nn.Linear(input_size, nm, bias=False)

        self.g_c = nn.Linear(nm, nm)
        self.g_last = nn.Linear(n, nm, bias=False)
        self.g_x = nn.Linear(input_size, nm, bias=False)

        # Output gate is conditioned on c_t(:, M) and x_t, then broadcast to M substates.
        self.o_last = nn.Linear(n, n)
        self.o_x = nn.Linear(input_size, n, bias=False)

        # beta(p,m): not-jump probability in Eq. 8.
        self.beta_logits = nn.Parameter(torch.zeros(n, m))

        # Eq. 1 interstate transition: a_(p,m),(q,n).
        # Stored as logits over destination (q,n) for each source (p,m).
        self.interstate_logits = nn.Parameter(torch.empty(n, m, n, m))
        # Eq. 10 state prediction probability matrix A_st.
        self.state_transition_logits = nn.Parameter(torch.empty(n, n))

        nn.init.xavier_uniform_(self.interstate_logits)
        nn.init.xavier_uniform_(self.state_transition_logits)

    def _compute_h_prev(self, c_prev: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        """
        Compute h_{t-1} from c_{t-1} using Eq. 7/8 style aggregation.
        Returns:
            h_prev: [batch, N]
            c_prev_star: [batch, N, M]
        """
        beta = torch.sigmoid(self.beta_logits).unsqueeze(0)  # [1, N, M]
        c_prev_star = c_prev * beta  # Eq. 8

        sum_except_last = c_prev_star[:, :, :-1].sum(dim=-1)  # [B, N], m < M
        last = c_prev_star[:, :, -1]  # [B, N], m = M

        # Eq. 1 transition probabilities over (q,n) per (p,m).
        a_full = torch.softmax(
            self.interstate_logits.view(self.num_macrostates, self.num_substates, -1),
            dim=-1,
        ).view(
            self.num_macrostates,
            self.num_substates,
            self.num_macrostates,
            self.num_substates,
        )
        # Eq. 7 requires a_(n,M),p: aggregate destination substates for each destination macrostate.
        a_nm_to_p = a_full[:, -1, :, :].sum(dim=-1)  # [N, N]
        jump = last @ a_nm_to_p  # [B, N]

        h_prev = sum_except_last + jump  # Eq. 7
        return h_prev, c_prev_star

    def forward(self, x_t: torch.Tensor, c_prev: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        """
        Args:
            x_t: [batch, input_size]
            c_prev: [batch, N, M]
        Returns:
            c_t: [batch, N, M]
            h_t: [batch, N]
        """
        bsz = x_t.size(0)
        n = self.num_macrostates
        m = self.num_substates

        h_prev, _c_prev_star = self._compute_h_prev(c_prev)

        f_t = torch.sigmoid(self.f_h(h_prev) + self.f_x(x_t)).view(bsz, n, m)
        i_t = torch.sigmoid(self.i_h(h_prev) + self.i_x(x_t)).view(bsz, n, m)
        if self.disable_forget_gate:
            f_t = torch.ones_like(f_t)
        if self.disable_input_gate:
            i_t = torch.ones_like(i_t)

        g_in = (
            self.g_c(c_prev.reshape(bsz, n * m))
            + self.g_last(c_prev[:, :, -1])
            + self.g_x(x_t)
        )
        if self.disable_tanh_gate:
            g_t = g_in.view(bsz, n, m)
        else:
            g_t = torch.tanh(g_in).view(bsz, n, m)

        # Eq. 6: c_t = c_{t-1} * G_fg + G_tanh * G_in
        c_t = c_prev * f_t + g_t * i_t

        # Eq. 5: output gate depends on c_t(:, M) and x_t.
        o_macro = torch.sigmoid(self.o_last(c_t[:, :, -1]) + self.o_x(x_t))  # [B, N]
        o_t = o_macro.unsqueeze(-1).expand(-1, -1, m)
        if self.disable_output_gate:
            o_t = torch.ones_like(o_t)

        # Eq. 9 style c**_t
        c_star_t = torch.tanh(c_t) * o_t

        # Eq. 10: h_t from c**_t and A_st
        state_a = torch.softmax(self.state_transition_logits, dim=-1)  # [N, N]
        h_t = c_star_t[:, :, :-1].sum(dim=-1) + (c_star_t[:, :, -1] @ state_a)
        return c_t, h_t


class EDRN(nn.Module):
    """
    Multi-step EDRN encoder.

    Input:
      x: [batch, seq_len, input_size]
    Output:
      outputs: [batch, seq_len, N]
      h_last: [batch, N]
    """

    def __init__(
        self,
        input_size: int,
        hidden_size: int,
        num_substates: int = 6,
        disable_input_gate: bool = False,
        disable_forget_gate: bool = False,
        disable_output_gate: bool = False,
        disable_tanh_gate: bool = False,
    ):
        super().__init__()
        self.input_size = input_size
        self.hidden_size = hidden_size  # N in the paper
        self.num_substates = num_substates  # M in the paper
        self.cell = EDRNCell(
            input_size,
            hidden_size,
            num_substates,
            disable_input_gate=disable_input_gate,
            disable_forget_gate=disable_forget_gate,
            disable_output_gate=disable_output_gate,
            disable_tanh_gate=disable_tanh_gate,
        )

    def forward(
        self,
        x: torch.Tensor,
        lengths: Optional[torch.Tensor] = None,
        h0: Optional[torch.Tensor] = None,
        c0: Optional[torch.Tensor] = None,
    ) -> Tuple[torch.Tensor, torch.Tensor]:
        batch, seq_len, _ = x.shape
        device = x.device

        if c0 is None:
            c_t = torch.zeros(
                batch,
                self.hidden_size,
                self.num_substates,
                device=device,
                dtype=x.dtype,
            )
            if h0 is not None:
                c_t[:, :, 0] = h0
        else:
            c_t = c0

        h_t = torch.zeros(batch, self.hidden_size, device=device, dtype=x.dtype)
        if h0 is not None:
            h_t = h0

        outputs = []
        if lengths is not None:
            lengths = lengths.to(device)

        for t in range(seq_len):
            x_t = x[:, t, :]
            c_new, h_new = self.cell(x_t, c_t)

            if lengths is not None:
                active = (t < lengths).float().unsqueeze(-1)
                c_active = active.unsqueeze(-1)
                h_t = active * h_new + (1.0 - active) * h_t
                c_t = c_active * c_new + (1.0 - c_active) * c_t
            else:
                c_t, h_t = c_new, h_new

            outputs.append(h_t.unsqueeze(1))

        outputs = torch.cat(outputs, dim=1)
        return outputs, h_t


class EDRNClassifier(nn.Module):
    """
    Token-id classifier: embedding -> EDRN -> masked mean pooling -> classifier.
    """

    def __init__(
        self,
        vocab_size: int,
        embed_dim: int,
        hidden_size: int,
        num_classes: int,
        num_substates: int = 6,
        padding_idx: int = 0,
        dropout: float = 0.2,
        disable_input_gate: bool = False,
        disable_forget_gate: bool = False,
        disable_output_gate: bool = False,
        disable_tanh_gate: bool = False,
    ):
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, embed_dim, padding_idx=padding_idx)
        self.encoder = EDRN(
            embed_dim,
            hidden_size,
            num_substates=num_substates,
            disable_input_gate=disable_input_gate,
            disable_forget_gate=disable_forget_gate,
            disable_output_gate=disable_output_gate,
            disable_tanh_gate=disable_tanh_gate,
        )
        self.dropout = nn.Dropout(dropout)
        self.classifier = nn.Linear(hidden_size, num_classes)

    def forward(
        self,
        tokens: torch.Tensor,
        lengths: Optional[torch.Tensor] = None,
    ) -> torch.Tensor:
        emb = self.embedding(tokens)
        outputs, _ = self.encoder(emb, lengths=lengths)

        if lengths is None:
            pooled = outputs.mean(dim=1)
        else:
            mask = (
                torch.arange(outputs.size(1), device=outputs.device)
                .unsqueeze(0)
                .expand(outputs.size(0), -1)
            ) < lengths.unsqueeze(1)
            mask = mask.unsqueeze(-1).float()
            pooled = (outputs * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1.0)

        pooled = self.dropout(pooled)
        logits = self.classifier(pooled)
        return logits


if __name__ == "__main__":
    # Minimal sanity check.
    batch, seq_len = 4, 12
    vocab_size, num_classes = 500, 2

    model = EDRNClassifier(
        vocab_size=vocab_size,
        embed_dim=100,
        hidden_size=35,
        num_substates=6,
        num_classes=num_classes,
    )

    x = torch.randint(1, vocab_size, (batch, seq_len))
    lengths = torch.tensor([12, 10, 8, 6])
    y = torch.randint(0, num_classes, (batch,))

    logits = model(x, lengths)
    loss = nn.CrossEntropyLoss()(logits, y)
    loss.backward()

    print("logits shape:", logits.shape)
    print("loss:", float(loss.item()))
