"""Exact unbounded bit operations on Python's signed integers."""

UNBOUNDED_BIT_OPERATIONS = """
(define-fun-rec and_nat ((lhs Int) (rhs Int)) Int
  (ite (or (<= lhs 0) (<= rhs 0)) 0
    (+ (* (mod lhs 2) (mod rhs 2)) (* 2 (and_nat (div lhs 2) (div rhs 2))))))
(define-fun and_int ((lhs Int) (rhs Int)) Int
  (ite (< lhs 0)
    (ite (< rhs 0)
      (let ((l (- (- lhs) 1)) (r (- (- rhs) 1))) (- (- (- 1) l) (- r (and_nat l r))))
      (- rhs (and_nat (- (- lhs) 1) rhs)))
    (ite (< rhs 0) (- lhs (and_nat lhs (- (- rhs) 1))) (and_nat lhs rhs))))
(define-fun-rec pow_two ((shift Int)) Int
  (ite (<= shift 0) 1 (* 2 (pow_two (- shift 1)))))
"""


def operation(operator: str, left: str, right: str) -> str:
    if operator in {"<<", ">>"}:
        scale = (
            str(1 << int(right))
            if right.isdecimal() and int(right) <= 1024
            else f"(pow_two {right})"
        )
        return f"({'*' if operator == '<<' else 'div'} {left} {scale})"
    if left == right:
        return "0" if operator == "^" else left
    common = and_expression(left, right)
    if operator == "&":
        return common
    subtraction = common if operator == "|" else f"(* 2 {common})"
    return f"(- (+ {left} {right}) {subtraction})"


def and_expression(left: str, right: str) -> str:
    if left.isdecimal():
        left, right = right, left
    if right.isdecimal():
        mask = int(right)
        if not mask & (mask + 1):
            return f"(mod {left} {mask + 1})"
    return f"(and_int {left} {right})"
