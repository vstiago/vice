;;; vice-test.el --- ERT unit tests for vice.el -*- lexical-binding: t; -*-

;;; Commentary:
;; Offline ERT tests covering NDJSON framing, JSON-RPC dispatch, 16-color
;; bidirectional sync overlays, parameter building, rendering, and cleanup.

;;; Code:

(require 'ert)
(require 'vice)

(ert-deftest vice-test-ndjson-chunk-framing ()
  "Verify partial chunks are buffered until newline and parsed completely."
  (let ((vice--rx-buffer ""))
    (should (null (vice--parse-ndjson-chunk "{\"jsonrpc\":\"2.0\",\"id\":1")))
    (let ((msgs (vice--parse-ndjson-chunk
                 ",\"result\":{\"ok\":true}}\n{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"x\":42}}\n")))
      (should (= (length msgs) 2))
      (should (= (alist-get 'id (nth 0 msgs)) 1))
      (should (= (alist-get 'id (nth 1 msgs)) 2))
      (should (eq (alist-get 'ok (alist-get 'result (nth 0 msgs))) t))
      (should (= (alist-get 'x (alist-get 'result (nth 1 msgs))) 42)))
    (should (string-empty-p vice--rx-buffer))))

(ert-deftest vice-test-ndjson-malformed-line-ignored ()
  "Malformed JSON lines are skipped without dropping subsequent valid lines."
  (let ((vice--rx-buffer ""))
    (let ((msgs (vice--parse-ndjson-chunk "not-json\n{\"id\":9,\"result\":\"ok\"}\n")))
      (should (= (length msgs) 1))
      (should (= (alist-get 'id (car msgs)) 9)))))

(ert-deftest vice-test-dispatch-invokes-and-clears-callback ()
  "Dispatching a response calls its registered callback once and removes it."
  (let ((vice--pending (make-hash-table :test 'eql))
        (captured nil))
    (puthash 7 (lambda (res err) (setq captured (list res err))) vice--pending)
    (vice--dispatch-message '((id . 7) (result . ((instruction_count . 3)))))
    (should (equal (alist-get 'instruction_count (car captured)) 3))
    (should (null (cadr captured)))
    (should (= (hash-table-count vice--pending) 0))))

(ert-deftest vice-test-line-color-wraps-16-palette ()
  "Line color wraps deterministically across the 16-color palette."
  (should (= (length vice-sync-colors) 16))
  (should (string= (vice--line-color 1) (nth 0 vice-sync-colors)))
  (should (string= (vice--line-color 16) (nth 15 vice-sync-colors)))
  (should (string= (vice--line-color 17) (nth 0 vice-sync-colors))))

(ert-deftest vice-test-build-compile-params ()
  "Compile RPC params include buffer text, path, compiler_id, flags, and syntax."
  (with-temp-buffer
    (insert "int add(int a, int b) { return a + b; }\n")
    (setq vice--compiler-id "clang")
    (setq vice--extra-args '("-O2" "-std=c17"))
    (let ((params (vice--build-compile-params (current-buffer))))
      (should (string= (alist-get 'compiler_id params) "clang"))
      (should (equal (alist-get 'extra_args params) ["-O2" "-std=c17"]))
      (should (string= (alist-get 'syntax params) vice-syntax))
      (should (string-match-p "int add" (alist-get 'source_text params))))))

(ert-deftest vice-test-render-and-sync-overlays ()
  "Rendering populates asm buffer and paints matching overlays in both buffers."
  (let ((src-buf (generate-new-buffer " *vice-test-src*"))
        (asm-buf (generate-new-buffer " *vice-test-asm*")))
    (unwind-protect
        (progn
          (with-current-buffer src-buf
            (insert "int add(int a, int b) {\n  return a + b;\n}\n"))
          (with-current-buffer asm-buf
            (vice-asm-mode))
          (vice--render-result
           src-buf
           asm-buf
           '((lines . (((text . "add:"))
                       ((text . "  lea eax, [rdi+rsi]"))
                       ((text . "  ret"))))
             (mappings . ((source_to_asm . ((2 . (2 3))))))))
          (with-current-buffer asm-buf
            (should (string-match-p "lea eax" (buffer-string)))
            (should (= (length vice--sync-overlays) 2)))
          (with-current-buffer src-buf
            (should (= (length vice--sync-overlays) 1)))
          (vice--clear-overlays src-buf)
          (vice--clear-overlays asm-buf)
          (with-current-buffer src-buf
            (should (null vice--sync-overlays))))
      (when (buffer-live-p src-buf) (kill-buffer src-buf))
      (when (buffer-live-p asm-buf) (kill-buffer asm-buf)))))

(ert-deftest vice-test-fail-all-pending ()
  "Failing pending requests invokes every callback with an error alist."
  (let ((vice--pending (make-hash-table :test 'eql))
        (errors nil))
    (puthash 1 (lambda (_r e) (push e errors)) vice--pending)
    (puthash 2 (lambda (_r e) (push e errors)) vice--pending)
    (vice--fail-all-pending "boom")
    (should (= (length errors) 2))
    (should (= (hash-table-count vice--pending) 0))
    (should (string= (alist-get 'message (car errors)) "boom"))))

(provide 'vice-test)

;;; vice-test.el ends here
