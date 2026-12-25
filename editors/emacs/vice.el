;;; vice.el --- Thin interactive compiler explorer client -*- lexical-binding: t; -*-

;; Copyright (C) 2026 vstiago
;; Author: vstiago
;; URL: https://github.com/vstiago/vice
;; Version: 0.8.0
;; Package-Requires: ((emacs "27.1"))
;; Keywords: languages, tools, assembly, compiler

;; This file is part of vice and is distributed under the MIT License.

;;; Commentary:

;; A zero-external-dependency Emacs client for `vice serve' communicating over
;; async UTF-8 NDJSON JSON-RPC 2.0 via `make-process'.  Provides side-by-side
;; assembly/IR/bytecode output, 16-color bidirectional sync overlays, and
;; idle-debounced recompilation.

;;; Code:

(require 'cl-lib)
(require 'json)
(require 'subr-x)

(defgroup vice nil
  "Interactive compiler explorer client backed by `vice serve'."
  :group 'tools
  :prefix "vice-")

(defcustom vice-command '("vice" "serve")
  "Command and arguments used to launch the `vice serve' RPC engine."
  :type '(repeat string)
  :group 'vice)

(defcustom vice-default-compiler "auto"
  "Default compiler adapter ID passed to `vice serve'."
  :type 'string
  :group 'vice)

(defcustom vice-debounce-seconds 0.4
  "Idle delay in seconds before recompiling after a buffer edit."
  :type 'number
  :group 'vice)

(defcustom vice-syntax "intel"
  "Assembly syntax dialect for x86/x86-64 targets (\"intel\" or \"att\")."
  :type '(choice (const "intel") (const "att"))
  :group 'vice)

(defcustom vice-demangle t
  "When non-nil, request symbol demangling from `vice-core'."
  :type 'boolean
  :group 'vice)

(defcustom vice-sync-colors
  '("#2d3a4b" "#3b2f4a" "#263f38" "#4a3b26"
    "#472c36" "#28414a" "#3e4226" "#422c40"
    "#2e3d52" "#3f3352" "#29473f" "#524129"
    "#4f303c" "#2c4952" "#454a2a" "#4a3047")
  "Sixteen-color palette for bidirectional source/assembly sync overlays."
  :type '(repeat string)
  :group 'vice)

(defconst vice--max-rx-bytes (* 16 1024 1024)
  "Maximum buffered incomplete NDJSON line size before resetting `vice--rx-buffer'.")

(defvar vice--process nil
  "Running `vice serve' subprocess, or nil.")

(defvar vice--rx-buffer ""
  "Incomplete trailing NDJSON chunk buffered from `vice--process'.")

(defvar vice--next-id 1
  "Monotonic JSON-RPC 2.0 request ID counter.")

(defvar vice--pending (make-hash-table :test 'eql)
  "Map from integer JSON-RPC request ID to callback function.")

(defvar-local vice--asm-buffer nil
  "Associated read-only assembly buffer for the current source buffer.")

(defvar-local vice--source-buffer nil
  "Source buffer associated with the current `vice-asm-mode' buffer.")

(defvar-local vice--compiler-id nil
  "Active compiler ID for the current source buffer.")

(defvar-local vice--extra-args nil
  "Active extra compiler flag list for the current source buffer.")

(defvar-local vice--debounce-timer nil
  "Pending idle timer used to debounce recompilation.")

(defvar-local vice--compile-seq 0
  "Monotonic per-buffer sequence number rejecting stale compile responses.")

(defvar-local vice--closing nil
  "Re-entrancy guard preventing recursive `vice-close' during `kill-buffer-hook'.")

(defvar-local vice--sync-overlays nil
  "List of bidirectional sync overlays owned by vice in this buffer.")

(define-derived-mode vice-asm-mode special-mode "Vice-Asm"
  "Major mode for read-only `vice' compiler output buffers."
  (setq-local truncate-lines t))

(defun vice--line-color (source-line)
  "Return sync overlay background hex color for 1-based SOURCE-LINE."
  (nth (mod (max 0 (1- source-line)) (length vice-sync-colors)) vice-sync-colors))

(defun vice--clear-overlays (buf)
  "Remove all vice sync overlays in buffer BUF."
  (when (buffer-live-p buf)
    (with-current-buffer buf
      (mapc #'delete-overlay vice--sync-overlays)
      (setq vice--sync-overlays nil))))

(defun vice--make-line-overlay (line color)
  "Create a full-line background overlay at 1-based LINE with COLOR."
  (save-excursion
    (goto-char (point-min))
    (when (zerop (forward-line (1- line)))
      (let* ((beg (line-beginning-position))
             (end (min (point-max) (1+ (line-end-position))))
             (ov (make-overlay beg end)))
        (overlay-put ov 'face `(:background ,color :extend t))
        (overlay-put ov 'vice-sync t)
        (push ov vice--sync-overlays)
        ov))))

(defun vice--apply-sync-overlays (src-buf asm-buf source-to-asm)
  "Apply bidirectional 16-color sync overlays to SRC-BUF and ASM-BUF.
SOURCE-TO-ASM is an alist mapping string/integer 1-based source line keys
to lists of 1-based assembly line numbers."
  (vice--clear-overlays src-buf)
  (vice--clear-overlays asm-buf)
  (dolist (entry source-to-asm)
    (let* ((raw-key (car entry))
           (src-line (cond
                      ((integerp raw-key) raw-key)
                      ((symbolp raw-key) (string-to-number (symbol-name raw-key)))
                      ((stringp raw-key) (string-to-number raw-key))
                      (t 0)))
           (asm-lines (cdr entry))
           (color (when (> src-line 0) (vice--line-color src-line))))
      (when (and color asm-lines)
        (when (buffer-live-p src-buf)
          (with-current-buffer src-buf
            (vice--make-line-overlay src-line color)))
        (when (buffer-live-p asm-buf)
          (with-current-buffer asm-buf
            (dolist (aline asm-lines)
              (when (integerp aline)
                (vice--make-line-overlay aline color)))))))))

(defun vice--parse-ndjson-chunk (chunk)
  "Append CHUNK to `vice--rx-buffer' and return complete parsed JSON messages.
Resets `vice--rx-buffer' if an incomplete line exceeds `vice--max-rx-bytes'."
  (setq vice--rx-buffer (concat vice--rx-buffer chunk))
  (let ((messages nil)
        (nl-pos nil))
    (while (setq nl-pos (string-match "\n" vice--rx-buffer))
      (let ((line (string-trim (substring vice--rx-buffer 0 nl-pos))))
        (setq vice--rx-buffer (substring vice--rx-buffer (1+ nl-pos)))
        (when (and (not (string-empty-p line))
                   (<= (string-bytes line) vice--max-rx-bytes))
          (condition-case nil
              (push (json-parse-string line
                                       :object-type 'alist
                                       :array-type 'list
                                       :null-object nil
                                       :false-object :false)
                    messages)
            (json-error nil)))))
    (when (> (string-bytes vice--rx-buffer) vice--max-rx-bytes)
      (setq vice--rx-buffer ""))
    (nreverse messages)))

(defun vice--dispatch-message (msg)
  "Dispatch a single parsed JSON-RPC 2.0 object MSG."
  (when (and (listp msg) (consp (car-safe msg)))
    (let* ((id (alist-get 'id msg))
           (cb (and (integerp id) (gethash id vice--pending))))
      (when cb
        (remhash id vice--pending)
        (funcall cb (alist-get 'result msg) (alist-get 'error msg))))))

(defun vice--process-filter (_proc chunk)
  "Process filter reading NDJSON lines from `vice serve'."
  (dolist (msg (vice--parse-ndjson-chunk chunk))
    (vice--dispatch-message msg)))

(defun vice--fail-all-pending (reason)
  "Invoke every pending RPC callback with an error alist describing REASON."
  (let ((err `((code . -32000) (message . ,reason)))
        (cbs nil))
    (maphash (lambda (_id cb) (push cb cbs)) vice--pending)
    (clrhash vice--pending)
    (dolist (cb cbs)
      (funcall cb nil err))))

(defun vice--process-sentinel (proc event)
  "Handle termination of `vice serve' process PROC on EVENT."
  (when (and (eq proc vice--process) (not (process-live-p proc)))
    (setq vice--process nil)
    (setq vice--rx-buffer "")
    (vice--fail-all-pending (format "vice serve exited: %s" (string-trim event)))))

(defun vice--ensure-process ()
  "Return live `vice serve' process, starting one if necessary."
  (unless (and vice--process (process-live-p vice--process))
    (setq vice--rx-buffer "")
    (setq vice--process
          (make-process
           :name "vice-serve"
           :command vice-command
           :connection-type 'pipe
           :coding 'utf-8-unix
           :noquery t
           :filter #'vice--process-filter
           :sentinel #'vice--process-sentinel)))
  vice--process)

(defun vice--rpc-request (method params callback)
  "Send async JSON-RPC 2.0 request METHOD with PARAMS and invoke CALLBACK."
  (let* ((proc (vice--ensure-process))
         (id vice--next-id)
         (payload `((jsonrpc . "2.0")
                    (id . ,id)
                    (method . ,method)
                    (params . ,params))))
    (setq vice--next-id (1+ vice--next-id))
    (puthash id callback vice--pending)
    (process-send-string proc (concat (json-serialize payload) "\n"))
    id))

(defun vice--build-compile-params (src-buf)
  "Build `compile' RPC params alist from source buffer SRC-BUF."
  (with-current-buffer src-buf
    (let* ((src-path (or (buffer-file-name src-buf) (buffer-name src-buf)))
           (cid (or vice--compiler-id vice-default-compiler))
           (pane-id (format "emacs-%s" (buffer-name src-buf)))
           (text (buffer-substring-no-properties (point-min) (point-max)))
           (args (vconcat (or vice--extra-args nil))))
      `((source_text . ,text)
        (source_path . ,src-path)
        (compiler_id . ,cid)
        (pane_id . ,pane-id)
        (extra_args . ,args)
        (syntax . ,vice-syntax)
        (demangle . ,(if vice-demangle t :false))))))

(defun vice--render-result (src-buf asm-buf result)
  "Render `compile' RPC RESULT into read-only ASM-BUF and paint sync overlays."
  (when (buffer-live-p asm-buf)
    (let* ((lines (alist-get 'lines result))
           (mappings (alist-get 'mappings result))
           (src-to-asm (alist-get 'source_to_asm mappings))
           (diags (alist-get 'diagnostics result))
           (text (if lines
                     (mapconcat (lambda (ln) (or (alist-get 'text ln) "")) lines "\n")
                   (if diags
                       (mapconcat (lambda (d)
                                    (format "; %s" (or (alist-get 'message d) "error")))
                                  diags "\n")
                     "; (no output)"))))
      (with-current-buffer asm-buf
        (let ((inhibit-read-only t)
              (pos (point)))
          (erase-buffer)
          (insert text "\n")
          (goto-char (min pos (point-max)))))
      (vice--apply-sync-overlays src-buf asm-buf src-to-asm))))

(defun vice--format-explain-result (mnemonic result)
  "Format `explain_opcode' RPC RESULT for MNEMONIC, handling JSON `:false'."
  (if (eq (alist-get 'found result) t)
      (mapconcat #'identity (alist-get 'lines result) " | ")
    (format "No opcode help found for '%s'" mnemonic)))

(defun vice--schedule-compile (&rest _ignored)
  "Schedule an idle-debounced recompilation for the current source buffer."
  (when (and vice--asm-buffer (buffer-live-p vice--asm-buffer))
    (when (timerp vice--debounce-timer)
      (cancel-timer vice--debounce-timer))
    (let ((buf (current-buffer)))
      (setq vice--debounce-timer
            (run-with-idle-timer
             vice-debounce-seconds
             nil
             (lambda ()
               (when (buffer-live-p buf)
                 (with-current-buffer buf
                   (setq vice--debounce-timer nil)
                   (when (and vice--asm-buffer (buffer-live-p vice--asm-buffer))
                     (vice-compile))))))))))

(defun vice--on-kill-buffer ()
  "Clean up vice timers, overlays, and linked pane when a buffer is killed."
  (unless vice--closing
    (vice-close t)))

;;;###autoload
(defun vice-compile ()
  "Compile the current source buffer via `vice serve' and refresh the mirror pane."
  (interactive)
  (let ((src-buf (current-buffer)))
    (unless (and vice--asm-buffer (buffer-live-p vice--asm-buffer))
      (user-error "No active vice pane for this buffer; run M-x vice-open first"))
    (setq vice--compile-seq (1+ vice--compile-seq))
    (let ((asm-buf vice--asm-buffer)
          (seq vice--compile-seq)
          (params (vice--build-compile-params src-buf)))
      (vice--rpc-request
       "compile"
       params
       (lambda (result err)
         (when (and (buffer-live-p src-buf)
                    (buffer-live-p asm-buf)
                    (= seq (buffer-local-value 'vice--compile-seq src-buf))
                    (eq asm-buf (buffer-local-value 'vice--asm-buffer src-buf)))
           (if err
               (message "vice error: %s" (or (alist-get 'message err) err))
             (vice--render-result src-buf asm-buf result))))))))

;;;###autoload
(defun vice-open (&optional compiler-id)
  "Open a side-by-side `vice' compiler output pane for the current buffer.
With optional COMPILER-ID, select that compiler adapter."
  (interactive (list (read-string (format "Compiler (%s): " vice-default-compiler)
                                  nil nil vice-default-compiler)))
  (let* ((src-buf (current-buffer))
         (cid (if (and compiler-id (not (string-empty-p compiler-id)))
                  compiler-id
                vice-default-compiler))
         (asm-name (format "*vice: %s*" (buffer-name src-buf)))
         (asm-buf (get-buffer-create asm-name)))
    (with-current-buffer asm-buf
      (vice-asm-mode)
      (setq vice--source-buffer src-buf)
      (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t))
    (setq vice--compiler-id cid)
    (setq vice--asm-buffer asm-buf)
    (add-hook 'after-change-functions #'vice--schedule-compile nil t)
    (add-hook 'kill-buffer-hook #'vice--on-kill-buffer nil t)
    (display-buffer-in-side-window asm-buf '((side . right) (slot . 0) (window-width . 0.5)))
    (vice-compile)))

;;;###autoload
(defun vice-set-flags (flags)
  "Set compiler FLAGS string for the current buffer and recompile."
  (interactive "sCompiler flags: ")
  (setq vice--extra-args (split-string-and-unquote flags))
  (when (and vice--asm-buffer (buffer-live-p vice--asm-buffer))
    (vice-compile)))

;;;###autoload
(defun vice-explain-opcode (&optional mnemonic)
  "Display offline ISA documentation for MNEMONIC (defaults to symbol at point)."
  (interactive
   (list (let ((sym (thing-at-point 'symbol t)))
           (read-string (if sym (format "Opcode (%s): " sym) "Opcode: ") nil nil sym))))
  (when (and mnemonic (not (string-empty-p mnemonic)))
    (let* ((src-buf (if (derived-mode-p 'vice-asm-mode) vice--source-buffer (current-buffer)))
           (cid (when (buffer-live-p src-buf)
                  (buffer-local-value 'vice--compiler-id src-buf)))
           (params `((mnemonic . ,mnemonic)
                     (arch . "auto")
                     ,@(when cid `((compiler_id . ,cid))))))
      (vice--rpc-request
       "explain_opcode"
       params
       (lambda (result err)
         (if err
             (message "vice explain error: %s" (or (alist-get 'message err) err))
           (message "%s" (vice--format-explain-result mnemonic result))))))))

;;;###autoload
(defun vice-close (&optional from-kill-hook)
  "Close the `vice' output pane and clear sync overlays.
Works from either the source buffer or the `*vice: ...*' output buffer.
When FROM-KILL-HOOK is non-nil, avoids re-killing the buffer being killed."
  (interactive)
  (let* ((trigger-buf (current-buffer))
         (in-asm (derived-mode-p 'vice-asm-mode))
         (src-buf (if in-asm vice--source-buffer trigger-buf))
         (asm-buf (if in-asm
                      trigger-buf
                    (when (buffer-live-p src-buf)
                      (buffer-local-value 'vice--asm-buffer src-buf)))))
    (when (buffer-live-p src-buf)
      (with-current-buffer src-buf
        (unless vice--closing
          (setq vice--closing t)
          (unwind-protect
              (progn
                (setq vice--compile-seq (1+ vice--compile-seq))
                (when (timerp vice--debounce-timer)
                  (cancel-timer vice--debounce-timer)
                  (setq vice--debounce-timer nil))
                (remove-hook 'after-change-functions #'vice--schedule-compile t)
                (remove-hook 'kill-buffer-hook #'vice--on-kill-buffer t)
                (vice--clear-overlays src-buf)
                (setq vice--asm-buffer nil))
            (setq vice--closing nil)))))
    (when (buffer-live-p asm-buf)
      (with-current-buffer asm-buf
        (unless vice--closing
          (setq vice--closing t)
          (unwind-protect
              (progn
                (remove-hook 'kill-buffer-hook #'vice--on-kill-buffer t)
                (vice--clear-overlays asm-buf)
                (setq vice--source-buffer nil)
                (unless (and from-kill-hook (eq asm-buf trigger-buf))
                  (kill-buffer asm-buf)))
            (setq vice--closing nil)))))))

;;;###autoload
(defun vice-stop ()
  "Terminate the background `vice serve' subprocess."
  (interactive)
  (when (and vice--process (process-live-p vice--process))
    (delete-process vice--process))
  (setq vice--process nil)
  (setq vice--rx-buffer "")
  (vice--fail-all-pending "vice serve stopped"))

(provide 'vice)

;;; vice.el ends here
