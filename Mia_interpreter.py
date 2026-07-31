print("Mia interpreter v0.6")

SOURCE_FILE = "source.mia"

with open(SOURCE_FILE, "r") as f:
    raw_lines = f.readlines()

lines = [raw.rstrip("\n").rstrip("\r") for raw in raw_lines]

variables = {}
functions = {}  # name -> (param_names, body_start, body_end)
return_value = None


class MiaError(Exception):
    def __init__(self, message, line_no=None):
        if line_no is not None:
            message = f"Mia error (line {line_no + 1}): {message}"
        else:
            message = f"Mia error: {message}"
        super().__init__(message)


# ---------------------------------------------------------------------------
# Tokenizing helpers
# ---------------------------------------------------------------------------

def strip_comment(text):
    """Remove a trailing # comment, respecting quoted strings."""
    in_string = False
    for idx, ch in enumerate(text):
        if ch == '"':
            in_string = not in_string
        elif ch == "#" and not in_string:
            return text[:idx]
    return text


def tokenize(text):
    """Splits on whitespace, keeps quoted strings intact, splits out
    operator/punctuation characters even when glued to words."""
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch == '"':
            j = text.find('"', i + 1)
            if j == -1:
                j = n - 1
            tokens.append(text[i:j + 1])
            i = j + 1
        elif ch in "()[],%":
            tokens.append(ch)
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '"()[],%':
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


# ---------------------------------------------------------------------------
# Value resolution
# ---------------------------------------------------------------------------

def is_number(value):
    if not isinstance(value, str):
        return isinstance(value, (int, float))
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def is_list(value):
    return isinstance(value, list)


def coerce_input(raw_text):
    """Type-coerce a raw input() string: number -> normalized string form,
    otherwise pass through untouched."""
    raw_text_stripped = raw_text.strip()
    try:
        f = float(raw_text_stripped)
        return str(int(f)) if f.is_integer() else str(f)
    except (TypeError, ValueError):
        return raw_text


def resolve(value):
    if is_list(value):
        return value
    value = value.strip()
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return value[1:-1]
    if value in variables:
        return variables[value]
    return value


def as_number(value, line_no=None):
    resolved = resolve(value)
    if is_list(resolved):
        raise MiaError(f"cannot use list '{value}' as a number", line_no)
    try:
        return float(resolved)
    except (TypeError, ValueError):
        raise MiaError(f"'{value}' is not a number", line_no)


def format_number(result):
    return str(int(result)) if float(result).is_integer() else str(result)


def stringify(value):
    if is_list(value):
        return "[" + ", ".join(stringify(v) for v in value) + "]"
    return str(value)


# ---------------------------------------------------------------------------
# Expression parsing: multi-op with + - * / precedence, string/list concat,
# list literals, and index access via list[index] resolved at factor level.
# ---------------------------------------------------------------------------

class ExprParser:
    def __init__(self, tokens, line_no=None):
        self.tokens = tokens
        self.pos = 0
        self.line_no = line_no

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def advance(self):
        tok = self.peek()
        self.pos += 1
        return tok

    def parse(self):
        result = self.parse_expr()
        if self.pos != len(self.tokens):
            raise MiaError(f"unexpected token '{self.peek()}' in expression", self.line_no)
        return result

    def parse_expr(self):
        left = self.parse_term()
        while self.peek() in ("+", "-"):
            op = self.advance()
            right = self.parse_term()
            left = self.apply_op(left, op, right)
        return left

    def parse_term(self):
        left = self.parse_factor()
        while self.peek() in ("*", "/", "%"):
            op = self.advance()
            right = self.parse_factor()
            left = self.apply_op(left, op, right)
        return left

    def parse_factor(self):
        tok = self.peek()
        if tok is None:
            raise MiaError("unexpected end of expression", self.line_no)
        if tok == "(":
            self.advance()
            val = self.parse_expr()
            if self.peek() != ")":
                raise MiaError("expected ')' in expression", self.line_no)
            self.advance()
            return self.maybe_index(val)
        if tok == "[":
            return self.maybe_index(self.parse_list_literal())
        self.advance()
        val = resolve(tok)
        return self.maybe_index(val)

    def maybe_index(self, val):
        if self.peek() == "[":
            self.advance()
            idx_tokens = []
            while self.peek() not in ("]", None):
                idx_tokens.append(self.advance())
            if self.peek() != "]":
                raise MiaError("expected ']' after index", self.line_no)
            self.advance()
            idx_val = ExprParser(idx_tokens, self.line_no).parse()
            if not is_list(val):
                raise MiaError("indexing a non-list value", self.line_no)
            try:
                idx_int = int(float(idx_val))
                return val[idx_int]
            except (ValueError, IndexError):
                raise MiaError(f"index out of range or invalid: '{idx_val}'", self.line_no)
        return val

    def parse_list_literal(self):
        self.advance()  # consume '['
        items = []
        if self.peek() == "]":
            self.advance()
            return items
        while True:
            item_tokens = []
            depth = 0
            while self.peek() is not None and not (self.peek() in (",", "]") and depth == 0):
                t = self.advance()
                if t == "[":
                    depth += 1
                elif t == "]":
                    depth -= 1
                item_tokens.append(t)
            if not item_tokens:
                raise MiaError("empty list item", self.line_no)
            items.append(ExprParser(item_tokens, self.line_no).parse())
            if self.peek() == ",":
                self.advance()
                continue
            elif self.peek() == "]":
                self.advance()
                break
            else:
                raise MiaError("expected ',' or ']' in list literal", self.line_no)
        return items

    def apply_op(self, left, op, right):
        left_is_textual = isinstance(left, str) and not is_number(left)
        right_is_textual = isinstance(right, str) and not is_number(right)

        if op == "+" and is_list(left) and is_list(right):
            return left + right

        if op == "+" and (left_is_textual or right_is_textual or is_list(left) or is_list(right)):
            return stringify(left) + stringify(right)

        lnum = float(left) if isinstance(left, (int, float)) else as_number(str(left), self.line_no)
        rnum = float(right) if isinstance(right, (int, float)) else as_number(str(right), self.line_no)

        if op == "+":
            result = lnum + rnum
        elif op == "-":
            result = lnum - rnum
        elif op == "*":
            result = lnum * rnum
        elif op == "/":
            if rnum == 0:
                raise MiaError("division by zero", self.line_no)
            result = lnum / rnum
        elif op == "%":
            if rnum == 0:
                raise MiaError("modulo by zero", self.line_no)
            result = lnum % rnum
        else:
            raise MiaError(f"unknown operator '{op}'", self.line_no)
        return format_number(result)


def eval_expr(tokens, line_no=None):
    if len(tokens) == 0:
        raise MiaError("empty expression", line_no)
    return ExprParser(tokens, line_no).parse()


# ---------------------------------------------------------------------------
# Boolean condition parsing: and / or / not, comparisons, parens
# ---------------------------------------------------------------------------

CMP_OPS = ("==", "!=", ">=", "<=", ">", "<")


class CondParser:
    def __init__(self, tokens, line_no=None):
        self.tokens = tokens
        self.pos = 0
        self.line_no = line_no

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def peek_lower(self):
        p = self.peek()
        return p.lower() if isinstance(p, str) else p

    def advance(self):
        tok = self.peek()
        self.pos += 1
        return tok

    def parse(self):
        result = self.parse_or()
        if self.pos != len(self.tokens):
            raise MiaError(f"unexpected token '{self.peek()}' in condition", self.line_no)
        return result

    def parse_or(self):
        left = self.parse_and()
        while self.peek_lower() == "or":
            self.advance()
            right = self.parse_and()
            left = left or right
        return left

    def parse_and(self):
        left = self.parse_not()
        while self.peek_lower() == "and":
            self.advance()
            right = self.parse_not()
            left = left and right
        return left

    def parse_not(self):
        if self.peek_lower() == "not":
            self.advance()
            return not self.parse_not()
        return self.parse_atom()

    def parse_atom(self):
        if self.peek() == "(":
            # Ambiguous with expression parens; try to detect a boolean
            # sub-expression by scanning for and/or/not or a top-level
            # comparison operator inside the matching parens.
            save_pos = self.pos
            self.advance()
            depth = 1
            j = self.pos
            has_bool_kw = False
            while j < len(self.tokens) and depth > 0:
                t = self.tokens[j]
                if t == "(":
                    depth += 1
                elif t == ")":
                    depth -= 1
                elif depth == 1 and isinstance(t, str) and t.lower() in ("and", "or", "not") or (depth == 1 and t in CMP_OPS):
                    has_bool_kw = True
                j += 1
            if has_bool_kw:
                val = self.parse_or()
                if self.peek() != ")":
                    raise MiaError("expected ')' in condition", self.line_no)
                self.advance()
                return val
            else:
                self.pos = save_pos
                return self.parse_comparison()
        return self.parse_comparison()

    def parse_comparison(self):
        left_tokens = []
        depth = 0
        while self.peek() is not None:
            t = self.peek()
            if depth == 0 and t in CMP_OPS:
                break
            if depth == 0 and isinstance(t, str) and t.lower() in ("and", "or"):
                break
            if depth == 0 and t == ")":
                break
            if t == "(" or t == "[":
                depth += 1
            elif t == ")" or t == "]":
                depth -= 1
            left_tokens.append(self.advance())
        if not left_tokens:
            raise MiaError("expected expression in condition", self.line_no)

        if self.peek() in CMP_OPS:
            op = self.advance()
            right_tokens = []
            depth = 0
            while self.peek() is not None:
                t = self.peek()
                if depth == 0 and t in CMP_OPS:
                    break
                if depth == 0 and isinstance(t, str) and t.lower() in ("and", "or"):
                    break
                if depth == 0 and t == ")":
                    break
                if t == "(" or t == "[":
                    depth += 1
                elif t == ")" or t == "]":
                    depth -= 1
                right_tokens.append(self.advance())
            if not right_tokens:
                raise MiaError("expected right-hand side in comparison", self.line_no)
            left_val = eval_expr(left_tokens, self.line_no)
            right_val = eval_expr(right_tokens, self.line_no)
            return compare(left_val, op, right_val, self.line_no)
        else:
            val = eval_expr(left_tokens, self.line_no)
            return truthy(val)


def truthy(value):
    if is_list(value):
        return len(value) > 0
    if isinstance(value, str):
        if value == "" or value.lower() == "false" or value == "0":
            return False
        return True
    return bool(value)


def compare(left, op, right, line_no=None):
    if op == "==":
        if is_number(left) and is_number(right):
            return float(left) == float(right)
        return left == right
    if op == "!=":
        if is_number(left) and is_number(right):
            return float(left) != float(right)
        return left != right
    if op in (">", "<", ">=", "<="):
        if is_number(left) and is_number(right):
            l, r = float(left), float(right)
        elif isinstance(left, str) and isinstance(right, str):
            l, r = left, right
        else:
            raise MiaError(f"cannot compare '{left}' {op} '{right}'", line_no)
        if op == ">":
            return l > r
        if op == "<":
            return l < r
        if op == ">=":
            return l >= r
        if op == "<=":
            return l <= r
    raise MiaError(f"unknown operator '{op}'", line_no)


def eval_condition_tokens(tokens, line_no=None):
    return CondParser(tokens, line_no).parse()


# ---------------------------------------------------------------------------
# print — forgiving of missing/extra whitespace after the keyword, supports
# "+" concatenation as a single expression, otherwise legacy space-joining.
# ---------------------------------------------------------------------------

def print_value(text, line_no=None):
    text = text.strip()
    if text == "":
        print("")
        return
    tokens = tokenize(text)
    if len(tokens) >= 3 and "+" in tokens and _looks_like_single_expr(tokens):
        result = eval_expr(tokens, line_no)
        print(stringify(result))
        return
    parts = []
    for t in tokens:
        if t.startswith('"') and t.endswith('"') and len(t) >= 2:
            parts.append(t[1:-1])
        else:
            parts.append(stringify(resolve(t)))
    print("".join(parts))


def _looks_like_single_expr(tokens):
    ops = {"+", "-", "*", "/", "%"}
    for idx, t in enumerate(tokens):
        if idx % 2 == 1:
            if t not in ops:
                return False
        else:
            if t in ops:
                return False
    return True


# ---------------------------------------------------------------------------
# Block matching, comment-and-blank-aware
# ---------------------------------------------------------------------------

def get_parts(line_index):
    line = strip_comment(lines[line_index]).strip()
    if line == "":
        return []
    return tokenize(line)


def find_matching(start, open_kw, close_kw):
    depth = 1
    i = start + 1
    while i < len(lines):
        parts = get_parts(i)
        if parts and parts[0] == open_kw:
            depth += 1
        elif parts and parts[0] == close_kw:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise MiaError(f"missing matching '{close_kw}' for '{open_kw}'", start)


def resolve_input_prompt(inner):
    inner = inner.strip()
    if inner.startswith('"') and inner.endswith('"'):
        return inner[1:-1]
    if inner == "":
        return ""
    return stringify(resolve(inner))


# ---------------------------------------------------------------------------
# Function pre-scan: func name p1 p2 ... / endfunc
# ---------------------------------------------------------------------------

def prescan_functions():
    i = 0
    while i < len(lines):
        parts = get_parts(i)
        if parts and parts[0] == "func":
            if len(parts) < 2:
                raise MiaError("func requires a name", i)
            name = parts[1]
            param_names = parts[2:]
            end = find_matching(i, "func", "endfunc")
            functions[name] = (param_names, i + 1, end)
            i = end + 1
        else:
            i += 1


def call_function(name, arg_tokens, line_no):
    global return_value
    if name not in functions:
        raise MiaError(f"unknown function '{name}'", line_no)
    param_names, body_start, body_end = functions[name]

    arg_values = []
    current = []
    for t in arg_tokens:
        if t == ",":
            if current:
                arg_values.append(eval_expr(current, line_no))
                current = []
        else:
            current.append(t)
    if current:
        arg_values.append(eval_expr(current, line_no))

    if len(arg_values) != len(param_names):
        raise MiaError(
            f"function '{name}' expects {len(param_names)} argument(s), got {len(arg_values)}",
            line_no,
        )

    saved = {}
    for pname, pval in zip(param_names, arg_values):
        if pname in variables:
            saved[pname] = variables[pname]
        variables[pname] = pval

    prev_return = return_value
    return_value = None
    run_block(body_start, body_end)
    result = return_value
    return_value = prev_return

    for pname in param_names:
        if pname in saved:
            variables[pname] = saved[pname]
        else:
            del variables[pname]

    return result


# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------

def do_var_assignment(var_name, rhs, line_no):
    rhs = rhs.strip()
    if rhs.startswith("input(") and rhs.endswith(")"):
        inner = rhs[len("input("):-1]
        prompt = resolve_input_prompt(inner)
        raw = input(prompt)
        variables[var_name] = coerce_input(raw)
        return

    rhs_tokens = tokenize(rhs)
    if len(rhs_tokens) >= 2 and rhs_tokens[0] in functions and rhs_tokens[1] == "(":
        fname = rhs_tokens[0]
        if rhs_tokens[-1] != ")":
            raise MiaError(f"expected ')' closing call to '{fname}'", line_no)
        arg_tokens = rhs_tokens[2:-1]
        result = call_function(fname, arg_tokens, line_no)
        variables[var_name] = result if result is not None else ""
        return

    variables[var_name] = eval_expr(rhs_tokens, line_no)


# ---------------------------------------------------------------------------
# Main execution
# ---------------------------------------------------------------------------

def run_if_chain(i):
    """Handle if / elif* / else? / endif. Returns index just after endif."""
    parts = get_parts(i)
    end_index = find_matching(i, "if", "endif")

    branches = []
    depth = 1
    cond_tokens = parts[1:]
    branch_start = i + 1
    k = i + 1
    while k < end_index:
        p = get_parts(k)
        if p and p[0] == "if":
            depth += 1
        elif p and p[0] == "endif":
            depth -= 1
        elif depth == 1 and p and p[0] == "elif":
            branches.append((cond_tokens, branch_start, k))
            cond_tokens = p[1:]
            branch_start = k + 1
        elif depth == 1 and p and p[0] == "else":
            branches.append((cond_tokens, branch_start, k))
            cond_tokens = None
            branch_start = k + 1
        k += 1
    branches.append((cond_tokens, branch_start, end_index))

    for cond, b_start, b_end in branches:
        if cond is None or eval_condition_tokens(cond, i):
            run_block(b_start, b_end)
            break

    return end_index + 1


def run_block(start, end):
    global return_value
    i = start
    while i < end:
        raw_line = strip_comment(lines[i]).strip()

        if raw_line == "":
            i += 1
            continue

        parts = tokenize(raw_line)
        if not parts:
            i += 1
            continue
        cmd = parts[0]

        try:
            if cmd == "var" and len(parts) >= 3:
                var_name = parts[1]
                rhs = raw_line.split(None, 2)[2].strip()
                do_var_assignment(var_name, rhs, i)

            elif cmd in {"add", "sub", "mul", "div"} and len(parts) == 3:
                name = parts[1]
                current = as_number(name, i)
                value = as_number(parts[2], i)

                if cmd == "add":
                    result = current + value
                elif cmd == "sub":
                    result = current - value
                elif cmd == "mul":
                    result = current * value
                else:
                    if value == 0:
                        raise MiaError("division by zero", i)
                    result = current / value

                variables[name] = format_number(result)

            elif cmd == "push" and len(parts) >= 3:
                name = parts[1]
                if name not in variables or not is_list(variables[name]):
                    raise MiaError(f"'{name}' is not a list", i)
                value_text = raw_line.split(None, 2)[2]
                value_tokens = tokenize(value_text)
                variables[name].append(eval_expr(value_tokens, i))

            elif cmd == "print":
                remainder = raw_line[len("print"):].strip()
                print_value(remainder, i)

            elif cmd == "return":
                if len(parts) > 1:
                    rhs = raw_line.split(None, 1)[1]
                    return_value = eval_expr(tokenize(rhs), i)
                else:
                    return_value = ""
                return

            elif cmd == "func":
                end_block = find_matching(i, "func", "endfunc")
                i = end_block + 1
                continue

            elif cmd == "if" and len(parts) >= 2:
                i = run_if_chain(i)
                continue

            elif cmd == "while" and len(parts) >= 2:
                loop_end = find_matching(i, "while", "endwhile")
                cond_tokens = parts[1:]
                while eval_condition_tokens(cond_tokens, i):
                    run_block(i + 1, loop_end)
                    if return_value is not None:
                        return
                i = loop_end + 1
                continue

            elif cmd in ("elif", "else", "endif", "endwhile", "endfunc"):
                raise MiaError(f"unexpected '{cmd}' with no matching opener", i)

            else:
                raise MiaError(f"unknown or malformed statement: '{raw_line}'", i)

        except MiaError:
            raise
        except ZeroDivisionError:
            raise MiaError("division by zero", i)
        except Exception as e:
            raise MiaError(str(e), i)

        i += 1


if __name__ == "__main__":
    try:
        prescan_functions()
        run_block(0, len(lines))
    except MiaError as e:
        print(str(e))
        raise SystemExit(1)