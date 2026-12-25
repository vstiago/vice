;;; vice-test.el --- ERT unit tests for vice.el -*- lexical-binding: t; -*-

;;; Commentary:
;; Offline ERT tests covering NDJSON framing, JSON-RPC dispatch, 16-color
;; bidirectional sync overlays, parameter building, diagnostics, stale
;; sequence/sentinel rejection, explain_opcode :false handling, and cleanup.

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

(ert-deftest vice-test-ndjson-malformed-and-oversized ()
  "Malformed lines are skipped and oversized partial buffers reset cleanly."
  (let ((vice--rx-buffer "")
        (vice--max-rx-bytes 32))
    (let ((msgs (vice--parse-ndjson-chunk "not-json\n{\"id\":9,\"result\":\"ok\"}\n")))
      (should (= (length msgs) 1))
      (should (= (alist-get 'id (car msgs)) 9)))
    (should (null (vice--parse-ndjson-chunk (make-string 64 ?x))))
    (should (string-empty-p vice--rx-buffer))))

(ert-deftest vice-test-dispatch-guards-and-unknown-ids ()
  "Dispatch handles valid IDs, ignores unknown IDs, and skips non-objects."
  (let ((vice--pending (make-hash-table :test 'eql))
        (captured nil))
    (puthash 7 (lambda (res err) (setq captured (list res err))) vice--pending)
    ;; Non-object JSON values must not error.
    (vice--dispatch-message [1 2 3])
    (vice--dispatch-message "hello")
    (vice--dispatch-message nil)
    (vice--dispatch-message '((id . 999) (result . "unknown")))
    (should (= (hash-table-count vice--pending) 1))
    (vice--dispatch-message '((id . 7) (result . ((instruction_count . 3)))))
    (should (equal (alist-get 'instruction_count (car captured)) 3))
    (should (null (cadr captured)))
    (should (= (hash-table-count vice--pending) 0))))

(ert-deftest vice-test-stale-sentinel-ignored ()
  "Exit of an old process does not fail pending requests for a newer process."
  (let ((vice--process 'new-proc)
        (vice--pending (make-hash-table :test 'eql))
        (called nil))
    (puthash 1 (lambda (_r _e) (setq called t)) vice--pending)
    (cl-letf (((symbol-function 'process-live-p) (lambda (_p) nil)))
      (vice--process-sentinel 'old-proc "exited abnormally\n"))
    (should-not called)
    (should (= (hash-table-count vice--pending) 1))))

(ert-deftest vice-test-line-color-wraps-16-palette ()
  "Line color wraps deterministically across the 16-color palette."
  (should (= (length vice-sync-colors) 16))
  (should (string= (vice--line-color 1) (nth 0 vice-sync-colors)))
  (should (string= (vice--line-color 16) (nth 15 vice-sync-colors)))
  (should (string= (vice--line-color 17) (nth 0 vice-sync-colors))))

(ert-deftest vice-test-build-compile-params ()
  "Compile RPC params include buffer text, path, compiler_id, pane_id, and flags."
  (with-temp-buffer
    (insert "int add(int a, int b) { return a + b; }\n")
    (setq vice--compiler-id "clang")
    (setq vice--extra-args '("-O2" "-std=c17"))
    (let ((params (vice--build-compile-params (current-buffer))))
      (should (string= (alist-get 'compiler_id params) "clang"))
      (should (string-prefix-p "emacs-" (alist-get 'pane_id params)))
      (should (equal (alist-get 'extra_args params) ["-O2" "-std=c17"]))
      (should (string= (alist-get 'syntax params) vice-syntax))
      (should (string-match-p "int add" (alist-get 'source_text params))))))

(ert-deftest vice-test-explain-opcode-false-handling ()
  "JSON `:false' for `found' must report not-found instead of empty output."
  (should (string= (vice--format-explain-result "zzz" '((found . :false)))
                   "No opcode help found for 'zzz'"))
  (should (string= (vice--format-explain-result "add" '((found . t) (lines . ("add [x86-64]" "Integer addition"))))
                   "add [x86-64] | Integer addition")))

(ert-deftest vice-test-render-diagnostics-and-sync-overlays ()
  "Rendering populates assembly or diagnostics and paints bidirectional overlays."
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
          (vice--render-result
           src-buf
           asm-buf
           '((diagnostics . (((message . "syntax error"))))))
          (with-current-buffer asm-buf
            (should (string-match-p "; syntax error" (buffer-string)))
            (should (null vice--sync-overlays))))
      (when (buffer-live-p src-buf) (kill-buffer src-buf))
      (when (buffer-live-p asm-buf) (kill-buffer asm-buf)))))

(ert-deftest vice-test-stale-compile-response-ignored ()
  "A delayed compile callback with an older sequence number is dropped."
  (let ((src-buf (generate-new-buffer " *vice-test-seq-src*"))
        (asm-buf (generate-new-buffer " *vice-test-seq-asm*"))
        (saved-cb nil))
    (unwind-protect
        (cl-letf (((symbol-function 'vice--rpc-request)
                   (lambda (_method _params cb) (setq saved-cb cb) 1)))
          (with-current-buffer asm-buf (vice-asm-mode))
          (with-current-buffer src-buf
            (setq vice--asm-buffer asm-buf)
            (vice-compile)
            (let ((cb1 saved-cb))
              (vice-compile)
              (funcall cb1 '((lines . (((text . "STALE"))))) nil)
              (with-current-buffer asm-buf
                (should-not (string-match-p "STALE" (buffer-string))))
              (funcall saved-cb '((lines . (((text . "FRESH"))))) nil)
              (with-current-buffer asm-buf
                (should (string-match-p "FRESH" (buffer-string)))))))
      (when (buffer-live-p src-buf) (kill-buffer src-buf))
      (when (buffer-live-p asm-buf) (kill-buffer asm-buf)))))

(ert-deftest vice-test-close-and-kill-cleanup ()
  "Closing from asm buffer or killing src buffer cancels timer and clears overlays."
  (let ((src-buf (generate-new-buffer " *vice-test-close-src*"))
        (asm-buf (generate-new-buffer " *vice-test-close-asm*")))
    (with-current-buffer asm-buf
      (vice-asm-mode)
      (setq vice--source-buffer src-buf)
      (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t))
    (with-current-buffer src-buf
      (insert "int f() { return 1; }\n")
      (setq vice--asm-buffer asm-buf)
      (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t)
      (vice--schedule-compile)
      (let ((t1 vice--debounce-timer))
        (should (timerp t1))
        (vice--schedule-compile)
        (should (timerp vice--debounce-timer))
        (should-not (eq t1 vice--debounce-timer))))
    (with-current-buffer asm-buf
      (vice-close))
    (should-not (buffer-live-p asm-buf))
    (with-current-buffer src-buf
      (should (null vice--asm-buffer))
      (should (null vice--debounce-timer)))
    (kill-buffer src-buf)))

(ert-deftest vice-test-kill-src-kills-asm ()
  "Killing the source buffer cancels its timer and kills the linked asm buffer."
  (let ((src-buf (generate-new-buffer " *vice-test-ksrc-src*"))
        (asm-buf (generate-new-buffer " *vice-test-ksrc-asm*")))
    (with-current-buffer asm-buf
      (vice-asm-mode)
      (setq vice--source-buffer src-buf)
      (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t))
    (with-current-buffer src-buf
      (setq vice--asm-buffer asm-buf)
      (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t)
      (vice--schedule-compile))
    (kill-buffer src-buf)
    (should-not (buffer-live-p src-buf))
    (should-not (buffer-live-p asm-buf))))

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
