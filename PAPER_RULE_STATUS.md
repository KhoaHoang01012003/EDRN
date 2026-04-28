# Paper Rule Status (Repo Moi)

Tai lieu nay chi doi chieu voi **duong production hien tai** cua repo:

- `scripts/php/astsm_rewrite.php`
- `src/astsm/simplifier.py` cho orchestration va mock/fallback
- `src/opcode/extractor.py`
- `src/inference/service.py`

Muc tieu cua tai lieu nay la ghi ro phan nao dang:

- `implemented`: da co trong code va co vai tro thuc te trong production path
- `partial`: da co mot phan, nhung chua du de goi la ban tai hien sat paper
- `missing`: paper mo ta nhung repo hien tai chua co hoac chua the hien dung nghia

Khong co muc nao duoi day duoc dien giai vuot qua nhung gi paper mo ta trong doan text da trich.

---

## 1. Pipeline tong the

| Thanh phan paper | Trang thai | Ghi chu |
| --- | --- | --- |
| PHP -> AST bang PHP-Parser | implemented | `scripts/php/ast_dump.php` |
| ASTSM -> rewritten PHP | implemented | `scripts/php/astsm_rewrite.php` |
| VLD tren rewritten PHP | implemented | `src/opcode/extractor.py` mode `paper_vld_astsm` |
| Word2Vec vector size 100 | implemented | `configs/pipeline.yaml`, `src/embedding/word2vec_train.py` |
| Inference uu tien production ASTSM artifact | implemented | `src/inference/service.py` uu tien rewritten PHP / rewritten AST |

---

## 2. Algorithm 1: ASTSM traversal

Paper mo ta:
- duyet AST
- moi node co pha entering / leaving
- truoc khi roi node thi goi ham simplify theo loai node

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Duyet de quy theo node | implemented | `astsm_walk()` trong `scripts/php/astsm_rewrite.php` |
| Phan tach theo Statement / Expression / Scalar / Other | partial | code co branch theo node type, nhung khong mo hinh hoa tach ham y chang pseudocode |
| Cap nhat AST moi sau simplify | implemented | rewritten PHP duoc pretty-print tu AST da simplify |

Nhan xet ngan:
- Production path da di theo huong Algorithm 1.
- Tuy nhien phan `entering/leaving` trong paper chua duoc the hien thanh hai callback rieng dung nghia; code dang dung mot walker de xu ly hau tu, nghia la gan tinh than paper hon la tai hien hinh thuc 1:1.

---

## 3. Algorithm 2: handle_Statement()

### 3.1. Conditional statements (`If / ElseIf / Else`)

Paper mo ta:
- voi conditional statements, chi can quan tam xem sau nhanh re nhanh co thao tac lay input ngoai nhu `_GET`, `_POST`, ... hay khong
- paper liet ke `controllable_input = {_GET, _POST, _REQUEST, _COOKIE, _SESSION, _SERVER, _ENV}`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Khai bao tap controllable input | partial | `CONTROLLABLE_INPUTS` va `exprContainsControllableInput()` co ton tai trong `scripts/php/astsm_rewrite.php` |
| Thuc su dung controllable input de simplify conditional statements | implemented | `Stmt\If_` flatten toan bo branch blocks khi condition/blocks lien quan toi controllable input |
| Collapse branch khi dieu kien da tro thanh boolean chac chan | implemented | `Stmt\If_` trong `scripts/php/astsm_rewrite.php` |

Nhan xet ngan:
- Repo hien tai **co** co so de nhan dien controllable input.
- Repo hien tai da dung `controllable_input` de loai bo wrapper condition va giu lai cac branch blocks khi gap input co the bi attacker dieu khien.
- Ngoai ra no van giu rule collapse branch khi dieu kien da tro thanh `true/false`.

### 3.2. Custom function definitions

Paper mo ta:
- custom function duoc luu vao `R`
- node dinh nghia function bi loai khoi AST
- neu function duoc goi sau do, no bi lay ra khoi `R` va duoc executed conditionally

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Luu custom function vao `R` | implemented | `Stmt\Function_` trong `scripts/php/astsm_rewrite.php` |
| Loai node dinh nghia function khoi AST | implemented | `return null` tai rule `Stmt\Function_` |
| Danh dau function da duoc goi (`r_called`) | implemented | `Expr\FuncCall` |
| Kiem tra mismatch so tham so vao `Z` | implemented | `Expr\FuncCall` so sanh `count(params)` va `count(args)` |
| Remove from `R` va executed conditionally dung nghia paper | partial | repo hien tai inline duoc custom function don gian dang `return`-only; chua tai hien day du semantics `executed conditionally` nhu paper mo ta |

---

## 4. Algorithm 3: handle_Expression()

Paper neu ro cac child nodes chinh: `Variable`, `ConstFetch`, `ArrayDimFetch`, `Assign`, `AssignOp`, `BinaryOp`, `Array_`.

### 4.1. `Variable`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Neu bien ton tai trong `Q` thi thay bang gia tri tuong ung | implemented | `Expr\Variable` trong `scripts/php/astsm_rewrite.php` |

### 4.2. `ConstFetch`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Xu ly `ConstFetch` de thay bang gia tri tuong ung | partial | `exprToScalarValue()` chi xu ly `true/false`; khong thay the tong quat cho moi `ConstFetch` |

### 4.3. `ArrayDimFetch`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Neu bien mang da nam trong `Q` thi lay phan tu theo index | implemented | `Expr\ArrayDimFetch` |

### 4.4. `Array_`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Chuyen mang scalar thanh gia tri co the dua vao `Q`/thay the | implemented | `arrayNodeToValue()` va `Expr\Array_` |

### 4.5. `Assign`

Paper mo ta:
- neu right operand la constant thi dua vao `Q` va remove right operand khoi AST
- neu right operand la variable da nam trong `Q` thi thay bang gia tri trong `Q`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Bien -> bien, neu RHS co trong `Q` thi thay | implemented | `Expr\Assign` |
| Luu scalar/array vao `Q` | implemented | `Expr\Assign` |
| Remove right operand dung nghia hinh thuc paper | partial | code danh dau `astsm_drop_stmt` de bo ca statement, khong phai thao tac "xoa right operand" dung hinh thuc paper |

### 4.6. `AssignOp`

Paper mo ta:
- lay gia tri cu tu `Q`
- lay RHS neu co the resolve
- tinh toan
- cap nhat `Q`
- remove right operand

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Resolve RHS variable qua `Q` | implemented | `Expr\AssignOp` |
| Tinh toan va cap nhat `Q` | implemented | `applyBinary()` + `Expr\AssignOp` |
| Remove right operand dung nghia paper | partial | tuong tu `Assign`, code bo statement bang attribute |

### 4.7. `BinaryOp`

Paper mo ta:
- neu left/right la variable ton tai trong `Q` thi thay bang gia tri trong `Q`

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Thay left/right variable bang scalar tu `Q` | implemented | `Expr\BinaryOp` |
| Constant folding cac phep `+`, `.`, `-`, `*` | partial | code co them folding; paper trich doan hien co chi mo ta variable replacement ro rang |

### 4.8. Built-in function handling (`f_list`)

Paper mo ta:
- neu assignment dua tren ket qua built-in function, chi xu ly ten ham nam trong `f_list`
- `f_list` gom encoding, encryption/decryption, string processing functions

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Co allowlist `SAFE_FUNCTIONS` gan voi `f_list` | implemented | `SAFE_FUNCTIONS` trong `scripts/php/astsm_rewrite.php` |
| Evaluate ket qua built-in function khi co the | implemented | production path evaluate built-in trong `SAFE_FUNCTIONS` khi args resolve duoc thanh scalar/array |

---

## 5. Scalar strategy

Paper mo ta:
- khi entering scalar node: luu gia tri scalar
- khi leaving scalar node: thay bang reference position tuong ung
- ket qua function calls duoc convert va update vao node
- cuoi cung xoa scalar nodes khong con duoc tham chieu

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| Doc/scalarize gia tri scalar co ban | implemented | `exprToScalarValue()` va `scalarToNode()` |
| Luu scalar theo co che reference position | partial | repo co `scalar_pool` va gan `astsm_scalar_ref` noi bo, nhung chua phai co che thay node bang reference position day du |
| Replace scalar bang reference position khi leave | partial | repo gan internal scalar reference attribute, nhung khong bien emitted PHP thanh reference position |
| Remove unreferenced scalar nodes | partial | repo loai bo `Stmt\Expression` chi chua scalar/array/boolean constants va scalar trong cac statement bi prune |
| Chuyen ket qua function call thanh scalar node | implemented | built-in calls trong `SAFE_FUNCTIONS` duoc convert thanh scalar node neu evaluate thanh cong |

Nhan xet ngan:
- Day la phan lech lon nhat hien nay so voi paper.
- Neu muc tieu la reproduction nghien cuu sat hon nua, day la khu vuc can uu tien tiep theo.

---

## 6. Inference path so voi paper

| Rule | Trang thai | Bang chung |
| --- | --- | --- |
| `paper_vld_astsm` uu tien rewritten PHP de lay opcode | implemented | `src/inference/service.py` |
| `paper_astsm` uu tien rewritten AST artifact thay vi Python ASTSM | implemented | `src/inference/service.py` |
| AST views / effectiveness / flow steps uu tien ASTSM artifact production | implemented | `src/inference/service.py` |
| Fallback sang Python ASTSM khi khong co PHP/rewrite path | implemented | `src/inference/service.py` |

Nhan xet ngan:
- Dieu nay khong lam ASTSM "dung paper hon" ve thuat toan, nhung no giup **inference dung cung artifact production** voi pipeline training/extract, tranh tinh trang moi noi dung ASTSM mot kieu.

---

## 7. Ket luan trung thuc

Neu danh gia nghiem theo paper:

- Pipeline tong the: `implemented`
- Production artifact flow `ASTSM -> rewritten PHP -> VLD`: `implemented`
- `Q / R / Z`: `partial`
- Conditional strategy theo controllable input: `implemented/partial`
- Expression simplification co ban: `implemented/partial`
- Built-in function result evaluation theo `f_list`: `implemented`
- Scalar strategy: `partial`

Noi ngan gon:
- Repo moi hien tai da **dung huong hon** va **it sai hon** so voi paper.
- Tuy nhien no **chua phai** ban reproduction day du, dac biet o phan `Scalar` va `f_list` execution.
