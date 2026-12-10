// Turns <select class="searchable-select"> into select2 dropdowns, including inline rows added later.
'use strict';
(function ($) {
    function init(root) {
        $(root).find('select.searchable-select').not('[name*="__prefix__"]').each(function () {
            if (!$(this).data('select2')) {
                $(this).select2({width: 'style'});
            }
        });
    }
    $(function () { init(document); });
    $(document).on('formset:added', function (event, $row) {
        init($row ? $row : event.target);
    });
})(django.jQuery);
