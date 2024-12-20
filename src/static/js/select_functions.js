
//check, uncheck all

// TODO: Create a function to turn maybe to yes

// TODO: Create a function to turn maybe to no

function maybe2Yes() {
    const checkboxesYes = document.getElementsByName("yes_row");
    const checkboxesNo = document.getElementsByName("no_row");
    const checkboxesMaybe = document.getElementsByName("maybe_row");


}

// TODO: Create a function to turn maybe to yes
function toggle(source) {
   /*
+   * Toggle the checkboxes based on the state of the source checkbox.
+   * Update the counter based on the number of checkboxes toggled.
+   */

    const checkboxes = document.getElementsByName('check_row');
    let addValue = -1;
    if(source.checked){
        addValue = 1
    }
    let c = 0;
    for(var i=0, n=checkboxes.length;i<n;i++) {
      if (!(checkboxes[i].checked == source.checked)){
        checkboxes[i].checked = source.checked;
        c = c + addValue;
      }
    }
    let counter = document.querySelector(".article-counter");
    let counterBottom = document.querySelector(".article-counter-bottom");
    let p = parseInt(counter.textContent);
    counter.textContent = p + c;
    counterBottom.textContent = p + c;
  }
