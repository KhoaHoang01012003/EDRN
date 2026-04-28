# LaTeX Report Template – UIT
[![Open in Overleaf](https://img.shields.io/badge/Open%20in-Overleaf-green)](https://www.overleaf.com/read/cmxzvdvbnnwd#e310ee)
![LaTeX](https://img.shields.io/badge/Made%20with-LaTeX-blue)
![UIT](https://img.shields.io/badge/UIT-Report%20Template-orange)

## Giới thiệu

Đây là một template LaTeX dành cho báo cáo học tập tại UIT_HCM.

Template được thiết kế với mục tiêu:

- Dễ dùng 😌
- Bố cục rõ ràng, chuẩn báo cáo học phần
- Chỉ cần chỉnh nội dung, không phải lo format
- Phù hợp để dùng trên Overleaf (khuyến nghị)

## Cấu trúc thư mục

```
UIT_latex_template_report/
├── main.tex                    # File chính (compile từ đây)
├── preamble/
│   └── packages.tex            # Cấu hình format, font, lề
├── frontmatter/
│   ├── titlepage.tex           # Trang bìa
│   ├── acknowledgement.tex     # Lời cảm ơn
│   ├── abstract_introduction.tex
│   └── toc_lists.tex           # Mục lục, danh sách hình/bảng
├── chapters/
│   ├── chapter1.tex
│   ├── chapter2.tex
│   └── conclusion.tex
├── references/
│   └── references.tex          # Tài liệu tham khảo
└── images/                     # Chứa hình ảnh
```

> Mỗi phần nằm trong file riêng, rất dễ quản lý và chia việc nhóm.

## Cách sử dụng nhanh nhất (Overleaf – khuyến nghị)

1. Vào https://www.overleaf.com
2. New Project → Upload Project
3. Upload toàn bộ folder (hoặc file .zip)
4. Chọn compiler là **XeLaTeX**
5. Nhấn **Recompile** 🎉

> Không cần cài LaTeX trên máy, dùng được ở mọi nơi.

## Những file bạn cần chỉnh

### 1. Trang bìa – `frontmatter/titlepage.tex`

Chỉ cần sửa các thông tin sau:

```tex
REPORT TITLE HERE        % Tên báo cáo
Lecturer                % Giảng viên
Group                   % Nhóm
Class                   % Lớp
Course                  % Niên khóa
```

> Có sẵn bảng phân công công việc (optional) – Bỏ comment nếu muốn dùng cho báo cáo nhóm.

### 2. Nội dung báo cáo – thư mục `chapters/`

Mỗi chương nằm trong một file riêng:

```tex
\chapter{Tên chương}

\section{Tên mục}
Nội dung...

\subsection{Tên tiểu mục}
Nội dung...
```

> Có thể thêm / xóa chương rất dễ, chỉ cần chỉnh trong `main.tex`.

### 3. Hình ảnh

Bỏ hình vào thư mục `images/` rồi chèn bằng:

```tex
\begin{figure}[H]
\centering
\includegraphics[width=0.8\textwidth]{images/ten_hinh.png}
\caption{Mô tả hình}
\end{figure}
```

### 4. Tài liệu tham khảo – `references/references.tex`

Thêm tài liệu:

```tex
\bibitem{ref1}
Author, ``Title,'' Year. Available: \url{https://example.com}
```

Trích dẫn trong nội dung:

```tex
Theo nghiên cứu~\cite{ref1}.
```

## Viết tiếng Việt & tiếng Anh

Template hỗ trợ tốt cả tiếng Việt và tiếng Anh (XeLaTeX).

Ví dụ tiếng Việt:

```tex
\textvietnamese{Đây là nội dung tiếng Việt}
```

## Lưu ý quan trọng

- Luôn compile 2 lần để cập nhật mục lục
- Không dùng pdfLaTeX (sẽ lỗi font)
- Nếu lỗi lạ → thử Clear cached files trên Overleaf

## Phù hợp cho

- Báo cáo học phần
- Báo cáo nhóm
- Tiểu luận
- Đồ án nhỏ / seminar

## Tác giả

Template được chia sẻ với mục đích giúp sinh viên UIT viết báo cáo nhanh hơn và gọn gàng hơn. Bạn có thể tự do chỉnh sửa để phù hợp với môn học của mình.
---
Ps: Đây là template mình dùng cho cho report nhỏ một số môn trước đây, không khuyến khích quá tin tưởng vào template này 😝

**Chúc bạn viết báo cáo nhẹ đầu – ít stress – format vẫn xịn🥰!**


