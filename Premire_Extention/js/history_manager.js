/*jslint vars: true, plusplus: true, devel: true, nomen: true, indent: 4, maxerr: 50 */
/**
 * HistoryManager Module: Memento Pattern Engine lưu trữ bản chụp hoàn tác/làm lại và bộ nhớ cache theo Sequence.
 */
(function(window) {
    'use strict';

    function HistoryManager(maxSteps) {
        this.maxSteps = maxSteps || 40;
        this.undoStack = [];
        this.redoStack = [];
    }

    HistoryManager.prototype.pushSnapshot = function(blocks) {
        var snapshot = JSON.stringify(blocks);
        if (this.undoStack.length > 0 && this.undoStack[this.undoStack.length - 1] === snapshot) {
            return;
        }
        this.undoStack.push(snapshot);
        if (this.undoStack.length > this.maxSteps) {
            this.undoStack.shift();
        }
        this.redoStack = [];
    };

    HistoryManager.prototype.undo = function(currentBlocks) {
        if (this.undoStack.length === 0) return null;
        this.redoStack.push(JSON.stringify(currentBlocks));
        var previousState = this.undoStack.pop();
        return JSON.parse(previousState);
    };

    HistoryManager.prototype.redo = function(currentBlocks) {
        if (this.redoStack.length === 0) return null;
        this.undoStack.push(JSON.stringify(currentBlocks));
        var nextState = this.redoStack.pop();
        return JSON.parse(nextState);
    };

    HistoryManager.prototype.canUndo = function() {
        return this.undoStack.length > 0;
    };

    HistoryManager.prototype.canRedo = function() {
        return this.redoStack.length > 0;
    };

    HistoryManager.prototype.saveToStorage = function(sequenceId, blocks, sourcePath, originalBlocks) {
        try {
            var key = sequenceId || 'default';
            if (blocks && blocks.length > 0) {
                localStorage.setItem('auto_caption_active_' + key, JSON.stringify(blocks));
                localStorage.setItem('auto_caption_source_' + key, sourcePath || '');
            }
            if (originalBlocks && originalBlocks.length > 0) {
                localStorage.setItem('auto_caption_orig_' + key, JSON.stringify(originalBlocks));
            }
        } catch (e) {}
    };

    HistoryManager.prototype.loadFromStorage = function(sequenceId) {
        try {
            var key = sequenceId || 'default';
            var cached = localStorage.getItem('auto_caption_active_' + key);
            if (!cached) return null;
            return {
                blocks: JSON.parse(cached),
                sourcePath: localStorage.getItem('auto_caption_source_' + key) || '',
                origBlocks: JSON.parse(localStorage.getItem('auto_caption_orig_' + key) || '[]')
            };
        } catch (e) {
            return null;
        }
    };

    window.HistoryManager = HistoryManager;
})(window);
