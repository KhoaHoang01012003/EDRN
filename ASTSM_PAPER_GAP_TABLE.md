# ASTSM Paper Gap Table

Tai lieu nay doi chieu ASTSM trong repo voi ban dien giai paper ma ban da dich. Muc tieu la tra loi ro 5 cau hoi cho tung rule:

1. Rule trong paper la gi
2. Code hien tai nam o dau
3. Dang dung, partial, hay chua dung
4. Sai lech anh huong den dau
5. Nen sua truoc hay sau

Phan danh gia ben duoi uu tien theo production path dang chay that:

- `configs/pipeline.yaml:44-49`
- `scripts/php/astsm_rewrite.php`
- `src/astsm/simplifier.py` chi duoc xem la fallback / mirror

## Ket luan nhanh

- ASTSM hien tai dung huong paper, nhung chua phai ban reproduce sat paper.
- Hai diem lech lon nhat hien nay:
  - `custom function semantics` da duoc cai thien, nhung moi moi inline nhom ham tu che don gian `straight-line Assign / AssignOp + Return`
  - `scalar strategy` da duoc cai thien, nhung van chua tai hien tron ven co che `reference position` theo dung tinh chat hoc thuat cua paper
- `if / elseif / else` da duoc dieu chinh lai theo huong it can thiep hon: gap controllable input thi giu cau truc nhanh thay vi flatten toan bo block.
- `Assign / AssignOp` da duoc dieu chinh lai theo huong giam `drop whole statement` qua som: binding statement gio duoc prune theo `q_used` o post-pass thay vi bo ngay lap tuc.
- Neu muon uu tien sua de sat paper nhat, thu tu hop ly la:
  1. `R / custom function executed conditionally`
  2. `scalar reference position + remove unreferenced scalar`
  3. `if / elseif / else` flattening theo controllable input
  4. `ConstFetch` va cac chi tiet expression con thieu

## Bang doi chieu

| Rule trong ban dich paper | Code hien tai o dau | Dung / chua dung | Muc do sai lech | Impact | Uu tien sua |
| --- | --- | --- | --- | --- | --- |
| AST duyet theo 2 pha enter / leave; truoc khi roi node thi moi simplify node hien tai | `scripts/php/astsm_rewrite.php:379-407` | `partial` | Walker dang di de quy xuong con truoc roi moi xu ly node hien tai, nen gan voi `leave`, nhung khong tach thanh 2 callback enter / leave ro rang nhu paper | Nho den trung binh. Khong pha pipeline, nhung lam mot so rule kho the hien dung nghia paper | `P4` |
| Co cac mang `Q`, `R`, `Z` va danh sach `f_list` de giu state trong luc duyet | `scripts/php/astsm_rewrite.php:52-92` | `implemented` | Co du `q`, `q_used`, `r`, `r_called`, `z`, `SAFE_FUNCTIONS` | Nho. Day la nen tang dung huong | `P4` |
| `Q` luu bien da duoc gan gia tri; neu node dung bien do thi thay bang gia tri tu `Q` | `scripts/php/astsm_rewrite.php:494-518`, `scripts/php/astsm_rewrite.php:554-559`, `scripts/php/astsm_rewrite.php:584-590` | `implemented` | Variable replacement da co va duoc dung trong `Assign`, `Variable`, `BinaryOp` | Trung binh. Day la phan quan trong de giam nhieu AST/opcode | `P3` |
| `Q` co count flag de biet bien da duoc dung hay chua | `scripts/php/astsm_rewrite.php:85`, `scripts/php/astsm_rewrite.php:556`, `scripts/php/astsm_rewrite.php:589`, `scripts/php/astsm_rewrite.php:689` | `partial` | Co `q_used`, nhung hien tai chu yeu de thong ke meta; chua thay duoc dung de tiep tuc cat tia theo dung nghia paper | Nho den trung binh. Khong pha ket qua ngay, nhung cho thay rule chua di het | `P4` |
| `R` luu custom functions; gap node dinh nghia ham thi cat ca node khoi AST | `scripts/php/astsm_rewrite.php:708-711` | `implemented` | Hanh vi nay da co dung voi paper | Trung binh. Giu AST gon va dung tinh than paper | `P3` |
| Neu custom function duoc goi thi lay no tu `R` ra va executed conditionally | `scripts/php/astsm_rewrite.php:380-451`, `scripts/php/astsm_rewrite.php:840-849` | `partial` | Da co inline co dieu kien cho custom function don gian dang `straight-line Assign / AssignOp + Return`, bind `args -> params`, va khong con `unset R` o lan goi dau. Tuy nhien cac body phuc tap hon co `if`, loop, side effect, nhieu return van chua duoc tai hien dung nghia paper | Lon nhat trong nhom con lai. Da giam mat nghia cho helper function don gian, nhung chua bao phu du webshell custom function phuc tap | `P1` |
| `Z` dung de nhot nhung custom function goi sai so luong tham so | `scripts/php/astsm_rewrite.php:621-625` | `implemented` | So sanh `expected` va `actual`, neu lech thi dua vao `z` | Nho den trung binh. Rule nay dung | `P4` |
| Statement simplification chi tap trung vao `If / ElseIf / Else` va function definition | `scripts/php/astsm_rewrite.php:413-449`, `scripts/php/astsm_rewrite.php:486-489` | `implemented` | Dung ve pham vi xu ly | Nho | `P4` |
| Voi conditional branch, ASTSM khong theo duoi moi input rac ma chi quet controllable input `_GET`, `_POST`, `_REQUEST`, `_COOKIE`, `_SESSION`, `_SERVER`, `_ENV` | `scripts/php/astsm_rewrite.php:73-81`, `scripts/php/astsm_rewrite.php:200-220`, `scripts/php/astsm_rewrite.php:669-670` | `implemented/partial` | Repo van dung dung tap controllable input, nhung da bo kieu flatten toan bo branch. Hien tai khi gap controllable input thi ASTSM giu nguyen cau truc `if / elseif / else` sau khi da simplify cac child nodes. Dieu nay sat hon voi phan paper dien giai, du van chua co bang chung rang day la ban tai hien dung 1:1 | Trung binh. Da giam ro opcode phinh gia do hop nhat tat ca branch, va giam sai lech semantics | `P2 done` |
| Neu condition da tro thanh boolean chac chan thi co the cat gon branch tuong ung | `scripts/php/astsm_rewrite.php:426-448` | `implemented` | Rule nay da co va hop ly theo tinh than simplify | Trung binh. Giam nhieu cau truc dieu kien du thua | `P3` |
| Expression simplification gom `Variable`, `ConstFetch`, `ArrayDimFetch`, `Array_`, `Assign`, `AssignOp`, `BinaryOp` | `scripts/php/astsm_rewrite.php:494-637` | `implemented` | Dung ve pham vi node chinh ma paper neu | Nho | `P4` |
| `Variable`: neu bien co trong `Q` thi thay truc tiep bang gia tri | `scripts/php/astsm_rewrite.php:554-559` | `implemented` | Day la rule dung va ro rang | Trung binh | `P3` |
| `ConstFetch`: neu la hang co the resolve thi thay bang gia tri tuong ung | `scripts/php/astsm_rewrite.php:121-128`, `scripts/php/astsm_rewrite.php:465-470` | `partial` | Hien tai moi resolve chac chan `true` va `false`; chua thay thay the tong quat hon | Nho den trung binh. Mat mot phan kha nang constant propagation | `P4` |
| `ArrayDimFetch`: neu mang da nam trong `Q` thi lay phan tu theo chi so | `scripts/php/astsm_rewrite.php:562-571` | `implemented` | Da co thay the theo chi so scalar | Trung binh | `P3` |
| `Array_`: neu mang gom du scalar thi dua thanh gia tri co the dua vao `Q` / thay the | `scripts/php/astsm_rewrite.php:574-579` | `implemented` | Da co `arrayNodeToValue()` + emit lai array | Trung binh | `P3` |
| `Assign`: neu RHS la constant thi dua vao `Q` va xoa RHS khoi AST; neu RHS la variable co trong `Q` thi thay bang gia tri trong `Q` | `scripts/php/astsm_rewrite.php:737-760`, `scripts/php/astsm_rewrite.php:557-594`, `scripts/php/astsm_rewrite.php:900-901` | `partial, improved` | Co thay RHS variable bang gia tri tu `Q`, co dua scalar/array vao `Q`, va khong con bo ca statement ngay lap tuc nua. Hien tai assignment binding duoc prune o post-pass dua tren `q_used`, nen it manh tay hon va gan paper hon. Tuy nhien van chua tai hien dung hinh thuc "xoa RHS" 1:1 | Trung binh. Da giam over-prune, rewritten PHP tu nhien hon, opcode on dinh hon | `P3 in progress` |
| `AssignOp`: lay RHS tu `Q` neu resolve duoc, tinh toan, cap nhat `Q`, roi xoa RHS | `scripts/php/astsm_rewrite.php:766-794`, `scripts/php/astsm_rewrite.php:557-594`, `scripts/php/astsm_rewrite.php:900-901` | `partial, improved` | Da tinh toan va cap nhat `Q`, va gio prune theo `q_used` thay vi drop whole statement ngay. Van chua dung nghia hoc thuat 1:1 cua "xoa RHS", nhung da sat paper hon va it mat nghia hon | Trung binh. Giam prune qua tay, nhat la voi binding khong duoc su dung ve sau | `P3 in progress` |
| `BinaryOp`: neu left / right la variable nam trong `Q` thi thay bang gia tri thuc | `scripts/php/astsm_rewrite.php:825-849` | `implemented` | Da thay bien ben trai / phai bang scalar/array tu `Q`; verify lai van on dinh sau khi sua `Assign / AssignOp` | Trung binh | `P3 reviewed` |
| `f_list` chi chua cac ham an toan nhu encode/decode/string processing, va neu goi duoc thi cap nhat ket qua vao node | `scripts/php/astsm_rewrite.php:52-71`, `scripts/php/astsm_rewrite.php:302-334`, `scripts/php/astsm_rewrite.php:852-856` | `implemented` | Huong xu ly nay van phu hop ban dich paper; sau khi sua `Assign / AssignOp`, smoke test built-in safe call van fold dung | Trung binh. Day la phan can giu vi webshell PHP hay obfuscate bang nhom ham nay | `P3 reviewed` |
| Scalar strategy: khi di vao scalar node thi luu gia tri scalar | `scripts/php/astsm_rewrite.php:107-130`, `scripts/php/astsm_rewrite.php:166-173` | `partial` | Co scalar extraction va scalar pool, nhung khong mo hinh hoa ro pha `enter` rieng | Trung binh | `P2` |
| Scalar strategy: khi roi scalar node thi thay gia tri goc bang reference position tuong ung | `scripts/php/astsm_rewrite.php:186-191`, `scripts/php/astsm_rewrite.php:682-686` | `partial` | Da doi sang tracked scalar node giu nguyen literal PHP va gan `astsm_scalar_ref` noi bo, nen khong con bien scalar thanh so tho trong rewritten PHP. Tuy nhien `reference position` van la metadata noi bo, chua phai artifact bieu dien ro rang nhu paper mo ta | Trung binh den lon. Da giam meo opcode rat nhieu, nhung van chua la ban tai hien hoc thuat 1:1 | `P1` |
| Ket qua built-in function call phai duoc convert va cap nhat vao vi tri node do | `scripts/php/astsm_rewrite.php:302-324`, `scripts/php/astsm_rewrite.php:629-631` | `implemented` | Neu args resolve duoc thi call safe function va tra lai scalar tracked node | Trung binh | `P3` |
| Scalar strategy: xoa moi scalar node khong con duoc tham chieu | `scripts/php/astsm_rewrite.php:480-544`, `scripts/php/astsm_rewrite.php:893-894` | `partial` | Da co post-pass `collectScalarUsage + pruneUnreferencedScalarStatements`, nen viec bo scalar khong con chi la xoa cung tay ngay trong walker nua. Tuy nhien pham vi prune hien tai van chu yeu la scalar-only statements, chua phu kin moi tinh huong `unreferenced scalar` theo paper | Trung binh den lon. Da dung huong hon va it bo qua tay hon, nhung van chua day du | `P1` |
| Rewritten ASTSM artifact phai duoc dua ve PHP de VLD doc tiep | `scripts/php/astsm_rewrite.php:668-671`, `src/opcode/extractor.py:175-188` | `implemented` | Day la production flow dung theo huong paper pipeline | Nho | `P4` |

## Giai thich ngan cho 4 muc uu tien

### P1 - Sua truoc

Day la nhom sai lech lam thay doi ngu nghia ASTSM ro nhat so voi paper:

- `Custom function executed conditionally`
- `Scalar reference position`
- `Remove unreferenced scalar`

Neu 3 muc nay chua sua, thi ASTSM hien tai van la "ban simplify hop ly", nhung chua phai ASTSM gan paper nhat.

### P2 - Sua ngay sau P1

Rule `if / elseif / else` dang flatten kha manh tay khi gap controllable input. Phan nay co the la ly do lam opcode sequence chua giong huong paper mong muon.

### P3 - Nhom can hoan thien de dep hon

Nhom nay chu yeu la cac expression rules da co, nhung can chinh lai cho sat hinh thuc paper hon:

- `Assign`
- `AssignOp`
- `BinaryOp`
- `Variable`
- `ArrayDimFetch`
- `Array_`
- `f_list`

### P4 - Nhom cuoi

Nhom nay khong phai diem nghen lon nhat:

- enter / leave formalization
- `q_used` su dung sau simplify
- `ConstFetch` mo rong
- metadata / thong ke

## Thu tu va de xuat va tiep theo

Neu muc tieu la "dua ASTSM sat paper nhat co the ma van giu pipeline chay duoc", thu tu sua hop ly la:

1. Mo rong `R` semantics cho custom function vuot qua `straight-line Assign / AssignOp + Return`, nhung van phai giu guard an toan
2. Tiep tuc day scalar strategy gan paper hon:
   - tach ro hon giua scalar definition va scalar reference
   - mo rong prune vuot qua scalar-only statements
3. Hoan thien `ConstFetch`, `Assign`, `AssignOp`

## Ghi chu ve Python fallback

Python fallback trong `src/astsm/simplifier.py` dang mirror lai production logic, khong lam ASTSM "dung paper hon".

Nhung diem mirror quan trong:

- state `Q / R / Z`: `src/astsm/simplifier.py:43-51`
- scalar ref noi bo: `src/astsm/simplifier.py:72-79`
- if flattening: `src/astsm/simplifier.py:351-390`
- custom function chi mark `r_called` / `z`: `src/astsm/simplifier.py:493-511`
- scalar handling: `src/astsm/simplifier.py:514-534`

Vi vay, neu sua ASTSM de sat paper, uu tien sua production PHP path truoc, roi moi dong bo fallback.
